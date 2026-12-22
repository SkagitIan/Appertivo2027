#!/usr/bin/env python3
"""Operate the deployed app through its authenticated ops endpoint.

  python scripts/ops.py beta find "Restaurant" "Address"  # see docs/BETA.md

  OPS_URL=https://<host> OPS_TOKEN=... python scripts/ops.py runs
  python scripts/ops.py synthesis <id>
  python scripts/ops.py sql "select status, count(*) from market_data_acquisitiontask group by 1"

Presets: api_calls (provider requests; pass via sql for filters), api_response <id>, ai_response <id>, runs, run <id>, quality_score <run id> (read-only data-quality checklist), pricegap_state <restaurant id> (customer-facing PriceGap state), syntheses, synthesis <id>, ai_calls, venue <place id>, resume <run id> (re-queues an interrupted report chain), synthesize <run id> (one capped AI call), retry_crawls <run id> (re-queue blocked website crawls, free fetch first), probe <url> (free website fetch verdict), outscraper <request id> (re-read a finished Outscraper response, free). lab_run <params.json> (start a prompt-lab experiment), lab_show <id>, lab_list. delivery_build <restaurant id> [--run] (preview, or queue one capped delivery menu build), delivery_show <build id>, price_check <restaurant id> [--run|--show|--add="Place name"] (menu price check: preview, queue, read, or add a rival by name), pricegap_share <restaurant id> (create the share preview without emailing anyone), price_dish <restaurant id> "fish sandwich" [--notes=..] [--price=N] [--run] | --show=<query id> (what rivals charge for a new dish: preview, queue, read), trends_refresh [--run] [--force] (national food trends brief), trends_show, specials_run <restaurant id> "ingredients" [--run], specials_show <request id>. Credentials are read from the environment
(or ~/.ops_env as KEY=VALUE lines) and never printed."""
import json
import os
import sys
import urllib.request

PRESET_ARG = {"specials_show": "request_id", "delivery_show": "build_id", "lab_show": "lab_id", "run": "run_id", "quality_score": "run_id", "pricegap_state": "restaurant_id", "synthesis": "synthesis_id", "venue": "place_id", "api_response": "request_pk", "ai_response": "request_pk"}


def load_env():
    path = os.path.expanduser("~/.ops_env")
    if os.path.exists(path):
        for line in open(path):
            if "=" in line:
                key, value = line.strip().split("=", 1)
                os.environ.setdefault(key, value)


def main(argv):
    load_env()
    if not argv:
        sys.exit(__doc__)
    if argv[0] == "beta":
        step = argv[1] if len(argv) > 1 else "plan"
        fields = {"find": ("name", "address"), "start": ("selection",), "rerun": ("id",), "status": ("id",), "revoke": ("id",), "plan": (), "revoke_all": ()}
        if step not in fields or len(argv[2:]) != len(fields[step]):
            sys.exit("beta [plan | find NAME ADDRESS | start SELECTION | rerun ID | status ID | revoke ID | revoke_all]")
        body = {"action": "beta", "args": {"step": step, **dict(zip(fields[step], argv[2:]))}}
    elif argv[0] == "resume":
        body = {"action": "resume_report_chain", "run_id": argv[1]}
    elif argv[0] == "retry_crawls":
        body = {"action": "retry_blocked_crawls", "run_id": argv[1]}
    elif argv[0] == "probe":
        body = {"action": "free_crawl_probe", "url": argv[1]}
    elif argv[0] == "outscraper":
        body = {"action": "outscraper_summary", "request_id": argv[1]}
    elif argv[0] == "synthesize":
        body = {"action": "synthesize", "run_id": argv[1]}
    elif argv[0] == "lab_run":  # lab_run <params.json>: start a prompt-lab experiment (one capped AI call)
        body = {"action": "lab_run", "params": json.load(open(argv[1]))}
    elif argv[0] == "delivery_build":  # delivery_build <restaurant id> [--run]
        body = {"action": "delivery_build", "params": {"restaurant_id": int(argv[1]), "run": "--run" in argv[2:]}}
    elif argv[0] == "pricegap_share":  # pricegap_share <restaurant id>: create the owner-approved public preview, no email
        body = {"action": "share_price_check", "params": {"restaurant_id": int(argv[1])}}
    elif argv[0] == "price_check":  # price_check <restaurant id> [--run | --show | --stop | --force-refresh]
        body = {"action": "price_check", "params": {"restaurant_id": int(argv[1]), "run": "--run" in argv[2:], "force_refresh": "--force-refresh" in argv[2:], "show": "--show" in argv[2:], "add": next((a.split("=", 1)[1] for a in argv[2:] if a.startswith("--add=")), ""), "stop": "--stop" in argv[2:], "menus_text": "--menus" in argv[2:], "match": "--match" in argv[2:], "llm_lab_id": next((a.split("=", 1)[1] for a in argv[2:] if a.startswith("--llm=")), "")}}
    elif argv[0] == "price_dish":  # price_dish <restaurant id> "fish sandwich" [--notes="..."] [--price=14] [--run]  |  price_dish <restaurant id> --show=<query id> [--price=14]
        opt = lambda name: next((a.split("=", 1)[1] for a in argv[2:] if a.startswith(name + "=")), "")
        words = [a for a in argv[2:] if not a.startswith("--")]
        body = {"action": "price_dish", "params": {"restaurant_id": int(argv[1]), "query": words[0] if words else "", "notes": opt("--notes"), "price": opt("--price"), "show": opt("--show"), "run": "--run" in argv[2:]}}
    elif argv[0] == "trends_refresh":  # trends_refresh [--run] [--force]
        body = {"action": "trends_refresh", "params": {"run": "--run" in argv[1:], "force": "--force" in argv[1:]}}
    elif argv[0] == "specials_run":  # specials_run <restaurant id> "ingredients" [--run]
        body = {"action": "specials_run", "params": {"restaurant_id": int(argv[1]), "ingredients": argv[2], "run": "--run" in argv[3:]}}
    elif argv[0] == "specials_photo":  # specials_photo <request id> [--run]: retry a failed photo
        body = {"action": "specials_photo", "params": {"request_id": int(argv[1]), "run": "--run" in argv[2:], "model": next((a.split("=", 1)[1] for a in argv[2:] if a.startswith("--model=")), "")}}
    elif argv[0] == "sql":
        body = {"sql": argv[1]}
    else:
        body = {"preset": argv[0], "args": {PRESET_ARG[argv[0]]: argv[1]} if argv[0] in PRESET_ARG else {}}
    request = urllib.request.Request(os.environ["OPS_URL"].rstrip("/") + "/ops/query/", json.dumps(body).encode(),
                                     {"Authorization": "Bearer " + os.environ["OPS_TOKEN"], "Content-Type": "application/json"})
    try:
        print(json.dumps(json.load(urllib.request.urlopen(request, timeout=30)), indent=1))
    except urllib.error.HTTPError as exc:
        print(exc.code, exc.read().decode()[:500])


if __name__ == "__main__":
    main(sys.argv[1:])
