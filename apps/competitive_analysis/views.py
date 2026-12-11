from datetime import timedelta
from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.contrib import messages
from django.contrib.admin.views.decorators import staff_member_required
from django.db.models import Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.text import slugify
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.competitive_analysis.models import AnalysisRun, AnalysisStage, DataCoverage, ResearchJob, WorkflowExecution
from apps.competitive_analysis.services.analysis import create_analysis_run, run_analysis
from apps.competitive_analysis.services.policies import require_provider_permission
from apps.competitive_analysis.services.research import run_research_job
from apps.integrations.services.places import GooglePlacesService, IntegrationNotConfigured
from apps.accounts.models import Organization
from apps.restaurants.models import ExternalBusinessIdentity
from apps.restaurants.models import Restaurant


def _workspace_context(active_app):
    return {
        "active_app": active_app,
        "workspace_apps": [
            {
                "key": "competitive",
                "name": "Restaurant Competitive Analysis",
                "description": "Local market report",
                "url": reverse("product-demo"),
                "number": "01",
                "status": "",
            },
            {
                "key": "menu",
                "name": "Menu & Profit",
                "description": "Coming soon",
                "url": reverse("menu-profit-preview"),
                "number": "02",
                "status": "Soon",
            },
        ],
    }


def demo_report(request):
    from django.shortcuts import redirect

    from apps.workspace.sample_report import sample_run

    if sample_run() is not None:
        return redirect("sample-report")
    return render(request, "competitive_analysis/demo_report.html", _workspace_context("competitive"))


def menu_profit_preview(request):
    return render(request, "competitive_analysis/menu_profit_preview.html", _workspace_context("menu"))


@staff_member_required
def dashboard(request):
    jobs = ResearchJob.objects.select_related("subject", "initiated_by")
    if not request.user.is_superuser:
        jobs = jobs.filter(subject__organization__memberships__user=request.user)
    jobs = jobs[:100]
    return render(request, "competitive_analysis/dashboard.html", {"jobs": jobs, **_workspace_context("competitive")})


def _available_organizations(request):
    if request.user.is_superuser:
        return Organization.objects.order_by("name")
    return Organization.objects.filter(memberships__user=request.user).distinct().order_by("name")


def _available_restaurants(request):
    if request.user.is_superuser:
        return Restaurant.objects.order_by("name")
    return Restaurant.objects.filter(organization__memberships__user=request.user).distinct().order_by("name")


def _accessible_job(request, job_id):
    jobs = ResearchJob.objects.select_related("subject")
    if not request.user.is_superuser:
        jobs = jobs.filter(subject__organization__memberships__user=request.user)
    return get_object_or_404(jobs, pk=job_id)


def _accessible_restaurant(request, restaurant_id):
    restaurants = Restaurant.objects.all()
    if not request.user.is_superuser:
        restaurants = restaurants.filter(organization__memberships__user=request.user)
    return get_object_or_404(restaurants, pk=restaurant_id)


@staff_member_required
def new_job(request):
    restaurants = _available_restaurants(request)
    organizations = _available_organizations(request)
    internal_mode = settings.APPERTIVO_INTERNAL_TOOL_MODE
    context = {"restaurants": restaurants, "organizations": organizations, "internal_mode": internal_mode, **_workspace_context("competitive")}
    if request.method == "POST":
        try:
            max_competitors = int(request.POST.get("max_competitors", "8"))
        except (InvalidOperation, ValueError):
            messages.error(request, "Enter a valid research configuration.")
            return render(request, "competitive_analysis/new_job.html", context)
        budget = None
        if not internal_mode:
            try:
                budget = Decimal(request.POST.get("budget", ""))
            except (InvalidOperation, ValueError):
                messages.error(request, "Enter a valid research budget.")
                return render(request, "competitive_analysis/new_job.html", context)
        if (budget is not None and (not budget.is_finite() or budget <= 0)) or not 1 <= max_competitors <= 8:
            messages.error(request, "Budget must be positive and competitors must be between 1 and 8.")
            return render(request, "competitive_analysis/new_job.html", context)
        period = 90
        place_id = request.POST.get("selected_place_id", "").strip()
        if place_id:
            identity = ExternalBusinessIdentity.objects.filter(
                provider="google_places", external_id=place_id,
            ).select_related("restaurant").first()
            if identity:
                restaurant = identity.restaurant
                if not request.user.is_superuser and not restaurants.filter(pk=restaurant.pk).exists():
                    messages.error(request, "You do not have access to the organization that owns this Google Place.")
                    return render(request, "competitive_analysis/new_job.html", context)
                organization_id = request.POST.get("organization_id")
                if organization_id and str(restaurant.organization_id) != organization_id:
                    messages.error(request, "That Google Place is already assigned to a different organization.")
                    return render(request, "competitive_analysis/new_job.html", context)
            else:
                organization = organizations.filter(pk=request.POST.get("organization_id")).first()
                if not organization and request.user.is_superuser and not Organization.objects.exists():
                    username = request.user.get_username()
                    organization = Organization.objects.create(
                        name=f"{username}'s Research Workspace",
                        slug=slugify(f"{username}-research-workspace") or "internal-research-workspace",
                        created_by=request.user,
                    )
                if not organization:
                    if not organizations.exists():
                        messages.error(request, "No organization is available to this staff account. Join or create an organization before adding a new Google Place.")
                    else:
                        messages.error(request, "Choose an organization you belong to for this new Google Place.")
                    return render(request, "competitive_analysis/new_job.html", context)
            try:
                require_provider_permission("google_places", "allow_store_content")
            except PermissionError as exc:
                messages.error(request, str(exc))
                return render(request, "competitive_analysis/new_job.html", context)
            if not identity:
                policy = require_provider_permission("google_places", "allow_store_content")
                retention = timezone.now() + timedelta(days=policy.retention_days) if policy.retention_days else None
                restaurant = Restaurant.objects.create(organization=organization, name=request.POST.get("selected_place_name", "").strip()[:200] or "Selected restaurant", address=request.POST.get("selected_place_address", "").strip()[:300], provider_managed_fields=["name", "address"], provider_data_expires_at=None if policy.allow_indefinite_retention else retention, created_by=request.user)
                GooglePlacesService().select_place(restaurant, place_id)
        else:
            restaurant = restaurants.filter(pk=request.POST.get("restaurant_id")).first()
            if not restaurant:
                messages.error(request, "Choose a restaurant you have access to, or select one from Google Places.")
                return render(request, "competitive_analysis/new_job.html", context)
        job = ResearchJob.objects.create(
            subject=restaurant, initiated_by=request.user, research_budget_usd=budget,
            configuration={
                "max_competitors": max_competitors,
                "review_period_days": period,
                "run_analysis": request.POST.get("run_analysis") == "on",
                "analysis_enable_ai": request.POST.get("analysis_enable_ai") == "on",
            },
        )
        messages.success(request, "Research job created. Run it below to acquire intelligence and, if selected, complete Phase 2 analysis.")
        return redirect("competitive-analysis:job-detail", job_id=job.pk)
    return render(request, "competitive_analysis/new_job.html", context)


@staff_member_required
def place_search(request):
    query = request.GET.get("q", "").strip()
    results = []
    error = ""
    if query:
        try:
            results = GooglePlacesService().autocomplete(query, region_codes=["US"])
        except (PermissionError, IntegrationNotConfigured) as exc:
            error = str(exc)
    template = "competitive_analysis/place_results_list.html" if request.headers.get("HX-Request") else "competitive_analysis/place_results.html"
    return render(request, template, {
        "results": results,
        "query": query,
        "error": error,
        "organizations": _available_organizations(request),
        "can_create_workspace": request.user.is_superuser and not Organization.objects.exists(),
        "internal_mode": settings.APPERTIVO_INTERNAL_TOOL_MODE,
    })


@staff_member_required
def job_detail(request, job_id):
    job = _accessible_job(request, job_id)
    if request.GET.get("progress") == "1":
        analysis = job.analysis_runs.order_by("-created_at").first()
        if analysis and analysis.status == AnalysisRun.Status.RUNNING:
            stage = analysis.stages.filter(status=AnalysisStage.Status.RUNNING).first()
            data = {
                "phase": "Phase 2 · Analysis",
                "stage": stage.name.replace("_", " ").capitalize() if stage else "Preparing analysis",
                "completed": stage.stage_order - 1 if stage else 0,
                "total": analysis.stages.count(),
            }
        elif job.status == ResearchJob.Status.RUNNING:
            stages = {
                "subject_identity_acquisition": "Retrieve restaurant details",
                "subject_source_discovery": "Find restaurant sources",
                "review_acquisition": "Collect recent reviews",
                "menu_acquisition": "Collect menu items",
                "marketing_research": "Review marketing sources",
                "regional_market_research": "Check the local market",
                "restaurant_dna": "Build the restaurant profile",
                "competitor_discovery": "Find nearby competitors",
                "competitor_qualification": "Evaluate competitors",
                "competitor_acquisition": "Collect competitor data",
            }
            key = job.current_stage
            if key.startswith("competitor_acquisition_"):
                key = "competitor_acquisition"
            data = {
                "phase": "Phase 1 · Research",
                "stage": stages.get(key, "Preparing research"),
                "completed": list(stages).index(key) if key in stages else 0,
                "total": len(stages),
            }
        else:
            data = {}
        return JsonResponse(data, headers={"Cache-Control": "no-store"})
    context = {
        "job": job,
        "internal_mode": settings.APPERTIVO_INTERNAL_TOOL_MODE,
        "executions": job.executions.select_related("restaurant").all(),
        "candidates": job.candidates.all(),
        "coverage": DataCoverage.objects.filter(job=job),
        "analysis_runs": job.analysis_runs.all(),
        **_workspace_context("competitive"),
    }
    return render(request, "competitive_analysis/job_detail_phase2.html", context)


@staff_member_required
@require_POST
def start_analysis(request, job_id):
    job = _accessible_job(request, job_id)
    if job.status not in {ResearchJob.Status.COMPLETED, ResearchJob.Status.PARTIAL}:
        messages.error(request, "Finish the Phase 1 research job before starting analysis.")
        return redirect("competitive-analysis:job-detail", job_id=job.pk)
    try:
        period = int(request.POST.get("review_period", job.configuration.get("review_period_days", 90)))
        run = job.analysis_runs.exclude(status=AnalysisRun.Status.PUBLISHED).order_by("-created_at").first()
        if not run:
            run = create_analysis_run(job, configuration={"review_period_days": period, "enable_ai": request.POST.get("enable_ai") == "on"})
        run = run_analysis(run.pk, publish=True)
    except Exception as exc:
        messages.error(request, f"Analysis could not start: {str(exc)[:300]}")
        return redirect("competitive-analysis:job-detail", job_id=job.pk)
    messages.success(request, f"Analysis finished with status: {run.get_status_display()}.")
    return redirect("competitive-analysis:analysis-detail", run_id=run.pk)


@staff_member_required
def analysis_detail(request, run_id):
    runs = AnalysisRun.objects.select_related("subject", "research_job")
    if not request.user.is_superuser:
        runs = runs.filter(subject__organization__memberships__user=request.user)
    run = get_object_or_404(runs, pk=run_id)
    return render(request, "competitive_analysis/analysis_detail.html", {
        **_workspace_context("competitive"),
        "run": run,
        "stages": run.stages.all(),
        "findings": run.findings.all(),
        "recommendations": run.recommendations.all(),
        "demand_signals": run.demand_signals.all(),
        "metrics": run.metrics.all(),
        "review_topics": run.review_classifications.all(),
        "product_matches": run.product_matches.select_related("subject_item", "competitor_item", "competitor").all()[:100],
    })


@staff_member_required
@require_POST
def retry_analysis_stage(request, run_id, stage_id):
    runs = AnalysisRun.objects.all()
    if not request.user.is_superuser:
        runs = runs.filter(subject__organization__memberships__user=request.user)
    run = get_object_or_404(runs, pk=run_id)
    stage = get_object_or_404(AnalysisStage, pk=stage_id, run=run)
    if stage.status not in {AnalysisStage.Status.FAILED, AnalysisStage.Status.BLOCKED, AnalysisStage.Status.PARTIAL, AnalysisStage.Status.SKIPPED}:
        messages.error(request, "Only failed, blocked, partial, or skipped analysis stages can be retried.")
        return redirect("competitive-analysis:analysis-detail", run_id=run.pk)
    stage.status = AnalysisStage.Status.PENDING
    # Keep one prior attempt marker so the runner clears partial derived output
    # before recomputing the stage.
    stage.attempt_count = 1
    stage.errors = []
    stage.completed_at = None
    stage.save(update_fields=["status", "attempt_count", "errors", "completed_at"])
    run.status = AnalysisRun.Status.PENDING
    run.completed_at = None
    run.published_at = None
    run.save(update_fields=["status", "completed_at", "published_at", "updated_at"])
    messages.success(request, "Analysis stage reset. Run the analysis command to retry it.")
    return redirect("competitive-analysis:analysis-detail", run_id=run.pk)


@staff_member_required
@require_POST
def run_job(request, job_id):
    job = _accessible_job(request, job_id)
    if job.status == ResearchJob.Status.RUNNING:
        messages.info(request, "This research job is already running.")
        return redirect("competitive-analysis:job-detail", job_id=job.pk)
    if not settings.APPERTIVO_INTERNAL_TOOL_MODE and (
        job.research_budget_usd is None or job.research_budget_usd <= 0
    ):
        messages.error(request, "Set a positive research budget before running the job.")
        return redirect("competitive-analysis:job-detail", job_id=job.pk)
    try:
        completed_job = run_research_job(job.pk)
    except Exception as exc:
        messages.error(request, f"Research run could not start: {str(exc)[:300]}")
    else:
        analysis_run = None
        if completed_job.status in {ResearchJob.Status.COMPLETED, ResearchJob.Status.PARTIAL} and completed_job.configuration.get("run_analysis"):
            analysis_run = completed_job.analysis_runs.exclude(status=AnalysisRun.Status.PUBLISHED).order_by("-created_at").first()
            if not analysis_run:
                latest_run = completed_job.analysis_runs.order_by("-created_at").first()
                if latest_run and latest_run.status == AnalysisRun.Status.PUBLISHED:
                    analysis_run = latest_run
                else:
                    try:
                        analysis_run = create_analysis_run(
                            completed_job,
                            configuration={
                                "review_period_days": completed_job.configuration.get("review_period_days", 90),
                                "enable_ai": bool(completed_job.configuration.get("analysis_enable_ai")),
                            },
                        )
                    except Exception as exc:
                        messages.warning(request, f"Phase 1 finished, but Phase 2 could not be prepared: {str(exc)[:300]}")
            if analysis_run and analysis_run.status != AnalysisRun.Status.PUBLISHED:
                try:
                    analysis_run = run_analysis(analysis_run.pk, publish=True)
                except Exception as exc:
                    messages.warning(request, f"Phase 1 finished, but Phase 2 could not complete: {str(exc)[:300]}")
                    analysis_run = None
        if analysis_run:
            messages.success(request, f"Research finished with status: {completed_job.get_status_display()}. Phase 2 analysis finished with status: {analysis_run.get_status_display()}.")
        else:
            messages.success(request, f"Research run finished with status: {completed_job.get_status_display()}.")
    return redirect("competitive-analysis:job-detail", job_id=job.pk)


@staff_member_required
@require_POST
def retry_stage(request, job_id, execution_id):
    job = _accessible_job(request, job_id)
    execution = get_object_or_404(WorkflowExecution, pk=execution_id, job=job)
    if execution.status not in {WorkflowExecution.Status.FAILED, WorkflowExecution.Status.BLOCKED, WorkflowExecution.Status.PARTIAL}:
        messages.error(request, "Only failed, blocked, or partial stages can be retried.")
        return redirect("competitive-analysis:job-detail", job_id=job.pk)
    execution.status = WorkflowExecution.Status.PENDING
    execution.error_message = ""
    execution.completed_at = None
    execution.save(update_fields=["status", "error_message", "completed_at"])
    job.status = ResearchJob.Status.PENDING
    job.completed_at = None
    job.save(update_fields=["status", "completed_at", "updated_at"])
    messages.success(request, "Stage is ready to retry. Run the research job command again.")
    return redirect("competitive-analysis:job-detail", job_id=job.pk)


@staff_member_required
def restaurant_detail(request, restaurant_id):
    restaurant = _accessible_restaurant(request, restaurant_id)
    profile = getattr(restaurant, "intelligence_profile", None)
    evidence = restaurant.intelligence_evidence.filter(may_store_content=True).filter(Q(expires_at__isnull=True) | Q(expires_at__gt=timezone.now()))
    return render(request, "competitive_analysis/restaurant_detail.html", {
        **_workspace_context("competitive"),
        "restaurant": restaurant, "profile": profile,
        "menus": restaurant.intelligence_menus.filter(Q(source_evidence__expires_at__isnull=True) | Q(source_evidence__expires_at__gt=timezone.now())).prefetch_related("items"),
        "reviews": restaurant.reviews.filter(Q(content_expires_at__isnull=True) | Q(content_expires_at__gt=timezone.now())).order_by("-published_at")[:100],
        "evidence": evidence, "coverage": restaurant.intelligence_coverage.all(),
    })



