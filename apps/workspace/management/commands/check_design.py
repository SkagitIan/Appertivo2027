"""Keep legacy styling budgets from growing during subsequent UI changes."""
import json
import re
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

RULES = {
    "colors": re.compile(r"(?<![\w-])#(?:[a-f\d]{3,4}|[a-f\d]{6}|[a-f\d]{8})\b|\brgba?\(", re.I),
    "inline": re.compile(r"<style\b|\sstyle\s*=", re.I),
    "fonts": re.compile(r"fonts\.googleapis\.com|@font-face|font-awesome|fontawesome|bootstrap-icons|lucide", re.I),
    "type": re.compile(r"font-size\s*:\s*\d+(?:\.\d+)?(?:px|rem)", re.I),
}


def counts(root):
    for pattern in ("templates/**/*.html", "apps/*/templates/**/*.html", "static/site/css/*.css"):
        for path in sorted(root.glob(pattern)):
            key = path.relative_to(root).as_posix()
            if key == "static/site/css/tokens.css":
                continue
            content = path.read_text()
            for name, rule in RULES.items():
                count = len(rule.findall(content))
                if count:
                    yield f"{key} {name}", count


class Command(BaseCommand):
    help = "Flag increases in literal colors, inline styling, font sources and type sizes"

    def handle(self, **options):
        root = Path(settings.BASE_DIR)
        limits = json.loads((root / "docs/design/style-limits.json").read_text())
        findings = [
            f"{key} increased from {limits.get(key, 0)} to {count}"
            for key, count in counts(root) if count > limits.get(key, 0)
        ]
        if findings:
            raise CommandError("\n".join(findings))
        self.stdout.write("Design checks passed")
