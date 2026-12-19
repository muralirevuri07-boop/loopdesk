import json

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from agents.evals import run_eval

GATES = {
    "min_triage": "triage_accuracy",
    "min_hit1": "retrieval_hit_at_1",
    "min_hit3": "retrieval_hit_at_3",
    "min_escalation_recall": "escalation_recall",
    "min_escalation_precision": "escalation_precision",
}


class Command(BaseCommand):
    help = "Run the agent eval suite against the configured (or overridden) providers."

    def add_arguments(self, parser):
        parser.add_argument("--llm", choices=["fake", "anthropic", "groq"])
        parser.add_argument("--embeddings", choices=["hash", "openai"])
        parser.add_argument("--json", dest="json_path", help="also write the full report to this file")
        for flag in GATES:
            parser.add_argument(f"--{flag.replace('_', '-')}", type=float, dest=flag)

    def handle(self, *args, **opts):
        if opts["llm"]:
            settings.LLM_PROVIDER = opts["llm"]
        if opts["embeddings"]:
            settings.EMBEDDING_PROVIDER = opts["embeddings"]
        report = run_eval()
        p = report["providers"]
        self.stdout.write(
            f"\nEval: {report['tickets']} tickets | llm={p['llm']} embeddings={p['embeddings']}"
        )
        for name, value in report["metrics"].items():
            self.stdout.write(f"  {name:<22} {value:.1%}")
        self.stdout.write(
            f"  tokens in/out          {report['tokens']['input']}/{report['tokens']['output']}"
        )
        self.stdout.write(f"  failed calls           {report['errors']}")
        if report["failures"]:
            self.stdout.write("\nMisses:")
            for f in report["failures"]:
                self.stdout.write(
                    f"  [{f['kind']}] {f['ticket']}: expected {f['expected']!r}, got {f['got']!r}"
                )
        if opts["json_path"]:
            with open(opts["json_path"], "w") as fh:
                json.dump(report, fh, indent=2)
        below = [
            f"{metric} {report['metrics'][metric]:.3f} < {opts[flag]}"
            for flag, metric in GATES.items()
            if opts[flag] is not None and report["metrics"][metric] < opts[flag]
        ]
        if below:
            raise CommandError("Eval gate failed: " + "; ".join(below))
