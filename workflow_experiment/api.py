import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import gettempdir
from threading import Event, Lock, Thread
import time
from uuid import UUID, uuid4

from fastapi import BackgroundTasks, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse
from starlette.middleware.trustedhost import TrustedHostMiddleware
from pydantic import BaseModel, Field, ValidationError

from .contracts import IntelligenceBundle, MenuId, PlaceId, RunManifest, RunRequest, Stage, StartRun
from .menu_trial import (
    MENU_RESEARCH_VERSION, MenuProvider, MenuResearchRequest, MenuTrial, SavedMenu, checkpoint_path, find_saved_menu,
    menu_host, read_checkpoint, write_checkpoint,
)
from .providers import LiveProviders, ProviderError, provider_credentials, summarize_provider_requests
from .durable import DurableRunStore
from .workflow import STAGE_BY_NUMBER, STAGE_SPECS, StageResult, Workflow

DIRECTORY = Path(__file__).resolve().parent
TERMINAL = {"completed", "partial", "failed"}
RERUNNABLE_STAGES = {spec.number for spec in STAGE_SPECS if spec.rerunnable}
MAX_WORKFLOW_ATTEMPTS = 3
logger = logging.getLogger(__name__)


class MenuExtractionRequest(BaseModel, extra="forbid"):
    focus: str = Field(default="", max_length=400)
    provider: MenuProvider = "openai"


def require_same_origin(request):
    origin = request.headers.get("origin")
    if origin and origin != f"{request.url.scheme}://{request.url.netloc}":
        raise HTTPException(403, "Open the experiment page to start a run.")


def create_app(credentials=None, menu_cache_dir=None):
    app = FastAPI(title="Appertivo Workflow Experiment")
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "testserver"])
    credentials = credentials if credentials is not None else provider_credentials()
    lock = Lock()
    menu_lock = Lock()
    if menu_cache_dir is None:
        menu_cache_dir = Path(gettempdir()) / "appertivo-menu-checkpoints"
    menu_cache_dir = Path(menu_cache_dir)
    run_store_dir = menu_cache_dir / "workflow-runs"
    job_store = DurableRunStore(run_store_dir / "jobs.sqlite")
    job_store.recover_stale()
    manifests = {}
    bundles = {}
    worker_stop = Event()
    execution_lock = Lock()

    def run_path(run_id, suffix):
        return run_store_dir / f"{run_id}.{suffix}.json"

    def checkpoint_path_for_run(run_id):
        return run_path(run_id, "checkpoint")

    def load_saved_runs():
        if not run_store_dir.is_dir():
            return
        for path in run_store_dir.glob("*.manifest.json"):
            try:
                run_id = UUID(path.name.split(".", 1)[0])
                manifest = RunManifest.model_validate_json(path.read_text(encoding="utf-8"))
                # Keep persisted experiment runs readable after the menu stage
                # was promoted from a loader to menu intelligence analysis.
                if len(manifest.stages) == 15 and manifest.stages[10].label == "Load saved menu":
                    manifest.stages[10].label = "Analyze menus"
                manifests[run_id] = manifest
                if manifest.status in {"queued", "running"}:
                    job_store.enqueue(run_id)
                bundle_path = run_path(run_id, "bundle")
                if bundle_path.is_file():
                    bundles[run_id] = IntelligenceBundle.model_validate_json(
                        bundle_path.read_text(encoding="utf-8")
                    )
            except (OSError, ValueError, ValidationError):
                logger.warning("Could not load saved workflow run %s.", path.name)

    def load_checkpoint(run_id):
        path = checkpoint_path_for_run(run_id)
        if not path.is_file():
            return None
        try:
            return IntelligenceBundle.model_validate_json(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, ValidationError):
            logger.warning("Could not load workflow checkpoint %s.", run_id)
            return None

    load_saved_runs()

    def save(manifest, bundle=None, checkpoint=None):
        run_id = manifest.request.run_id
        with lock:
            manifests[run_id] = manifest.model_copy(deep=True)
            if bundle is not None:
                bundles[run_id] = bundle
            try:
                run_store_dir.mkdir(parents=True, exist_ok=True)
                run_path(run_id, "manifest").write_text(
                    manifest.model_dump_json(), encoding="utf-8"
                )
                if bundle is not None:
                    run_path(run_id, "bundle").write_text(
                        bundle.model_dump_json(), encoding="utf-8"
                    )
                if checkpoint is not None:
                    checkpoint_path_for_run(run_id).write_text(
                        checkpoint.model_dump_json(), encoding="utf-8"
                    )
            except OSError:
                logger.warning("Could not persist workflow run %s.", run_id)

        job_store.touch(run_id)

    def prune():
        cutoff = datetime.now(UTC) - timedelta(days=30)
        expired = [key for key, item in manifests.items() if item.ended_at and item.ended_at < cutoff]
        for key in expired:
            manifests.pop(key, None)
            bundles.pop(key, None)

    def reset_for_retry(manifest, stage_number, next_retry_at):
        for stage in manifest.stages[stage_number - 1:]:
            stage.status = "pending"
            stage.started_at = None
            stage.ended_at = None
            stage.output = None
            stage.provider_requests = []
            stage.next_retry_at = next_retry_at
        manifest.status = "queued"
        manifest.ended_at = None

    def execute_job(job):
        run_id = job.run_id
        with execution_lock:
            manifest = manifests.get(run_id)
            if manifest is None:
                load_saved_runs()
                manifest = manifests.get(run_id)
            if manifest is None:
                job_store.fail(run_id, "The saved workflow manifest is unavailable.")
                return
            try:
                saved_menu = find_saved_menu(
                    menu_cache_dir, manifest.request.subject_place_id, manifest.request.menu_id
                )
            except (OSError, ValidationError):
                saved_menu = None
            checkpoint = load_checkpoint(run_id)
            manifest.status = "running"
            for stage in manifest.stages:
                if stage.status == "running":
                    stage.status = "pending"
            save(manifest)
        providers = None

        def provider_update(_call):
            if providers is None:
                return
            manifest.provider_requests = providers.snapshot_calls()
            manifest.cost_summary = summarize_provider_requests(manifest.provider_requests)
            operation = _call.get("operation") or "provider request"
            running_stage = next(
                (stage for stage in manifest.stages if stage.status == "running"), None
            )
            if running_stage is not None and operation.endswith(" poll"):
                manifest.progress_message = f"Waiting for {operation[:-5]} to finish..."
            with lock:
                manifests[manifest.request.run_id] = manifest.model_copy(deep=True)
            job_store.touch(manifest.request.run_id)

        providers = LiveProviders(credentials, menu_cache_dir, on_request=provider_update)
        heartbeat_stop = Event()

        def keep_job_leased():
            while not heartbeat_stop.wait(15):
                job_store.touch(run_id)

        heartbeat = Thread(target=keep_job_leased, name="appertivo-workflow-heartbeat", daemon=True)
        heartbeat.start()
        try:
            if checkpoint is not None:
                workflow = Workflow.from_bundle(
                    manifest, providers, checkpoint, saved_menu, menu_cache_dir
                )
            else:
                workflow = Workflow(manifest, providers, saved_menu, menu_cache_dir)
            workflow.run(save)
        except Exception as error:
            logger.error("Run %s stopped with %s.", manifest.request.run_id, type(error).__name__)
            for stage in manifest.stages:
                if stage.status == "running":
                    stage.status, stage.detail = "failed", "Unexpected workflow error."
                    stage.ended_at = datetime.now(UTC)
                elif stage.status == "pending":
                    stage.status, stage.detail = "skipped", "The workflow stopped before this stage."
            manifest.status = "failed"
            manifest.ended_at = datetime.now(UTC)
            manifest.warnings.append("The workflow stopped unexpectedly.")
            save(manifest)
            job_store.fail(run_id, error)
            return
        finally:
            heartbeat_stop.set()
            heartbeat.join(timeout=1)

        retry_stage = next((stage for stage in manifest.stages if stage.retryable), None)
        if retry_stage is not None and job.attempts < MAX_WORKFLOW_ATTEMPTS:
            delay = min(60, 2 ** max(0, job.attempts - 1))
            retry_at = datetime.now(UTC) + timedelta(seconds=delay)
            retry_stage.detail = f"{retry_stage.detail} Retrying automatically in {delay} seconds."
            reset_for_retry(manifest, retry_stage.number, retry_at)
            save(manifest, checkpoint=load_checkpoint(run_id))
            job_store.retry(run_id, retry_stage.detail, delay)
            return

        if retry_stage is not None:
            retry_stage.retryable = False
            retry_stage.detail = f"{retry_stage.detail} Automatic retries exhausted; continuing with available data."
            manifest.warnings.append(
                f"{retry_stage.label} remained incomplete after {job.attempts} attempts."
            )
            if manifest.status == "failed" and bundles.get(run_id) is not None:
                manifest.status = "partial"
            save(manifest, bundles.get(run_id))
        if manifest.status in TERMINAL:
            job_store.complete(run_id)

    def run_pending_once():
        job = job_store.claim()
        if job is not None:
            execute_job(job)

    def worker_loop():
        # BackgroundTasks handles the immediate local request. This worker is
        # the restart path: it picks up queued and recovered jobs after the
        # web process starts again.
        time.sleep(1.0)
        while not worker_stop.is_set():
            run_pending_once()
            worker_stop.wait(0.25)

    def execute_stage(manifest, bundle, stage_number):
        """Rerun one cache-backed stage against the last published bundle."""
        providers = None
        stage = manifest.stages[stage_number - 1]

        def provider_update(_call):
            if providers is None:
                return
            manifest.provider_requests = providers.snapshot_calls()
            manifest.cost_summary = summarize_provider_requests(manifest.provider_requests)
            with lock:
                manifests[manifest.request.run_id] = manifest.model_copy(deep=True)

        providers = LiveProviders(credentials, menu_cache_dir, on_request=provider_update)
        workflow = Workflow.from_bundle(manifest, providers, bundle, cache_dir=menu_cache_dir)
        try:
            requests_before = len(providers.snapshot_calls())
            stage.detail = "Running this stage from the saved bundle."
            workflow.progress(stage, "Refreshing the selected stage from saved data.")
            save(manifest)
            spec = STAGE_BY_NUMBER[stage_number]
            result = StageResult.from_raw(getattr(workflow, spec.runner)())
            result.provider_requests = providers.snapshot_calls()
            stage.status, stage.detail = result.status, result.detail
            stage.output = workflow.stage_output(stage_number)
            stage.gaps = list(result.gaps)
            stage.provider_requests = result.provider_requests[requests_before:]
            stage.ended_at = datetime.now(UTC)
            manifest.provider_requests = providers.snapshot_calls()
            manifest.cost_summary = summarize_provider_requests(manifest.provider_requests)
            published = workflow.publish()
            final_stage = manifest.stages[-1]
            final_stage.status = "completed"
            final_stage.detail = "Bundle schema and evidence links validated."
            final_stage.output = workflow.stage_output(15, published)
            manifest.ended_at = datetime.now(UTC)
            manifest.status = "partial" if manifest.warnings or stage.status == "partial" else "completed"
            save(manifest, published)
        except ProviderError as error:
            stage.status = "failed"
            stage.detail = str(error)
            stage.output = {"error": str(error)}
            stage.gaps = [str(error)]
            stage.provider_requests = providers.snapshot_calls()[requests_before:]
            stage.ended_at = datetime.now(UTC)
            warning = f"{stage.label} � {stage.detail}"
            if warning not in manifest.warnings:
                manifest.warnings.append(warning)
            manifest.ended_at = datetime.now(UTC)
            # Keep the previous published bundle available so a failed rerun
            # does not destroy the last usable result.
            manifest.status = "partial"
            save(manifest, bundle)
        except Exception:
            logger.exception("Rerun of stage %s for %s failed unexpectedly.", stage_number,
                             manifest.request.run_id)
            stage.status = "failed"
            stage.detail = "Unexpected workflow error."
            stage.output = {"error": stage.detail}
            stage.ended_at = datetime.now(UTC)
            manifest.status = "partial"
            manifest.ended_at = datetime.now(UTC)
            save(manifest, bundle)

    def get_manifest(run_id):
        prune()
        if run_id not in manifests:
            load_saved_runs()
        if run_id in manifests:
            return manifests[run_id]
        raise HTTPException(404, "Run unavailable.")

    @app.get("/", include_in_schema=False)
    def page():
        return FileResponse(DIRECTORY / "index.html")

    @app.get("/health")
    def health():
        return {"status": "ok", "live_available": bool(credentials.get("GOOGLE_PLACES_API_KEY")),
                "reviews_available": bool(credentials.get("OUTSCRAPER_API_KEY"))}

    @app.get("/runs/latest", response_model=RunManifest)
    def latest_run(response: Response):
        response.headers["Cache-Control"] = "no-store"
        load_saved_runs()
        prune()
        with lock:
            latest = max(manifests.values(), key=lambda item: item.request.requested_at,
                         default=None)
            if latest is None:
                raise HTTPException(404, "No run is available yet.")
            return latest

    @app.post("/runs", status_code=202)
    async def start(data: StartRun, background: BackgroundTasks, request: Request):
        require_same_origin(request)
        if not credentials.get("GOOGLE_PLACES_API_KEY"):
            raise HTTPException(503, "Set GOOGLE_PLACES_API_KEY and restart the experiment.")
        run_id = data.request_id or uuid4()
        with lock:
            try:
                previous = get_manifest(run_id)
            except HTTPException as error:
                if error.status_code != 404:
                    raise
            else:
                if (previous.request.subject_place_id != data.place_id
                        or (data.menu_id is not None and previous.request.menu_id != data.menu_id)):
                    raise HTTPException(409, "This request ID already belongs to a different run.")
                return {"run_id": run_id, "status": previous.status}
            if any(item.status not in TERMINAL for item in manifests.values()):
                raise HTTPException(409, "A run is already active. Wait for it to finish.")
            try:
                saved_menu = find_saved_menu(menu_cache_dir, data.place_id, data.menu_id)
            except (OSError, ValidationError) as error:
                raise HTTPException(500, "Could not read the saved menu.") from error
            if data.menu_id is not None and saved_menu is None:
                raise HTTPException(404, "Saved menu unavailable for this restaurant.")
            manifest = RunManifest(
                request=RunRequest(run_id=run_id, subject_place_id=data.place_id,
                                   requested_at=datetime.now(UTC),
                                   menu_id=saved_menu.menu_id if saved_menu else None),
                stages=[Stage(number=spec.number, label=spec.label) for spec in STAGE_SPECS],
            )
            manifests[run_id] = manifest.model_copy(deep=True)
            job_store.enqueue(run_id)
        background.add_task(run_pending_once)
        return {"run_id": run_id, "status": "queued"}

    @app.get("/runs/{run_id}", response_model=RunManifest)
    def run_status(run_id: UUID, response: Response):
        response.headers["Cache-Control"] = "no-store"
        with lock:
            return get_manifest(run_id)

    @app.post("/runs/{run_id}/stages/{stage_number}/rerun", status_code=202)
    async def rerun_stage(run_id: UUID, stage_number: int, background: BackgroundTasks,
                          request: Request):
        require_same_origin(request)
        if stage_number not in RERUNNABLE_STAGES:
            raise HTTPException(400, "Only Steps 11, 12, and 13 can be rerun independently right now.")
        with lock:
            manifest = get_manifest(run_id)
            if manifest.status not in TERMINAL:
                raise HTTPException(409, "Wait for the current run to finish before rerunning a stage.")
            bundle = bundles.get(run_id)
            if bundle is None:
                raise HTTPException(409, "This run has no validated bundle to rerun from.")
            if any(item.status not in TERMINAL for item in manifests.values()):
                raise HTTPException(409, "A run is already active. Wait for it to finish.")
            stage = manifest.stages[stage_number - 1]
            stage.status = "running"
            stage.started_at = datetime.now(UTC)
            stage.ended_at = None
            stage.detail = "Queued for rerun from the saved bundle."
            stage.output = None
            manifest.status = "running"
            manifest.ended_at = None
            manifests[run_id] = manifest.model_copy(deep=True)
        background.add_task(execute_stage, manifest, bundle.model_copy(deep=True), stage_number)
        return {"run_id": run_id, "stage": stage_number, "status": "queued"}

    @app.get("/runs/{run_id}/bundle", response_model=IntelligenceBundle)
    def bundle(run_id: UUID, response: Response):
        response.headers["Cache-Control"] = "no-store"
        with lock:
            manifest = get_manifest(run_id)
            if manifest.status not in {"completed", "partial"}:
                raise HTTPException(409, "A validated bundle is unavailable for this run.")
            return bundles[run_id]

    @app.post("/menu-trials/{place_id}/research")
    def menu_research(place_id: PlaceId, data: MenuResearchRequest, request: Request):
        require_same_origin(request)
        path = checkpoint_path(menu_cache_dir, place_id)
        providers = LiveProviders(credentials)
        with menu_lock:
            try:
                try:
                    saved = read_checkpoint(path)
                except ProviderError:
                    if not data.refresh:
                        raise
                    saved = None
                same_site = saved is not None and menu_host(saved.website) == menu_host(data.website)
                if saved is not None and not same_site and not data.refresh:
                    raise HTTPException(409, "The website has changed. Select Refresh research to use it.")
                current_research = saved is not None and saved.version == MENU_RESEARCH_VERSION
                reused = current_research and not data.refresh
                if not reused:
                    known_sources = saved.sources if same_site else ()
                    fresh = MenuTrial(providers).research(place_id, data.website, known_sources)
                    saved = fresh.merge(saved if current_research else None)
                    write_checkpoint(path, saved)
            except ProviderError as error:
                raise HTTPException(502, str(error)) from error
            except OSError as error:
                raise HTTPException(500, "Could not access the local menu checkpoint.") from error
        requests = providers.snapshot_calls()
        return {"reused": reused, "researched_at": saved.researched_at,
                "sources": saved.sources, "provider_requests": requests,
                "cost_summary": summarize_provider_requests(requests)}

    @app.post("/menu-trials/{place_id}/extract")
    def menu_extract(place_id: PlaceId, data: MenuExtractionRequest, request: Request):
        require_same_origin(request)
        providers = LiveProviders(credentials)
        with menu_lock:
            try:
                saved = read_checkpoint(checkpoint_path(menu_cache_dir, place_id))
                if saved is None:
                    raise HTTPException(409, "Save Step 9 research before extracting a menu.")
                if saved.version != MENU_RESEARCH_VERSION:
                    saved = MenuTrial(providers).research(place_id, saved.website, saved.sources)
                    write_checkpoint(checkpoint_path(menu_cache_dir, place_id), saved)
                menu, reused = MenuTrial(providers).extract_or_reuse(
                    menu_cache_dir, saved, data.focus, data.provider,
                )
            except ProviderError as error:
                raise HTTPException(502, str(error)) from error
            except OSError as error:
                raise HTTPException(500, "Could not access the local menu cache.") from error
        requests = providers.snapshot_calls()
        return {**menu.model_dump(mode="json"), "reused": reused,
                "provider_requests": requests, "cost_summary": summarize_provider_requests(requests)}

    @app.get("/menu-trials/{place_id}/menus/{menu_id}", response_model=SavedMenu)
    def get_saved_menu(place_id: PlaceId, menu_id: MenuId, response: Response):
        response.headers["Cache-Control"] = "no-store"
        try:
            saved = find_saved_menu(menu_cache_dir, place_id, menu_id)
        except (OSError, ValidationError) as error:
            raise HTTPException(500, "Could not read the saved menu.") from error
        if saved is None:
            raise HTTPException(404, "Saved menu unavailable.")
        return saved

    worker = None

    @app.on_event("startup")
    def start_worker():
        nonlocal worker
        worker = Thread(target=worker_loop, name="appertivo-workflow-recovery", daemon=True)
        worker.start()

    @app.on_event("shutdown")
    def stop_worker():
        worker_stop.set()
        if worker is not None:
            worker.join(timeout=1)

    return app


app = create_app()

