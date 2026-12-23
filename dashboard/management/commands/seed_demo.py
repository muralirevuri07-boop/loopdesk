from datetime import timedelta

from django.core.management.base import BaseCommand, CommandError
from django.db.models import Count
from django.utils import timezone

from accounts.models import Organization
from agents.evals import load_dataset
from agents.service import process
from knowledge.models import KnowledgeDoc
from knowledge.tasks import embed_document
from tickets.models import Ticket

SENDERS = [
    "ana@brightlabs.example", "raj@northwind.example", "mei@harbourco.example", "tom@kestrel.example",
    "lena@orchard.example", "omar@tidewater.example", "sofia@granite.example", "dev@startup.example",
]  # fmt: skip


class Command(BaseCommand):
    help = (
        "Fill an organisation with sample documents and tickets, handled by the real agents (safe to re-run)."
    )

    def add_arguments(self, parser):
        parser.add_argument("--org", default="demo", help="organisation slug (default: demo)")

    def handle(self, *args, **opts):
        try:
            org = Organization.objects.get(slug=opts["org"])
        except Organization.DoesNotExist:
            raise CommandError(
                f"No organisation with slug {opts['org']!r}. Create one with bootstrap_org first."
            ) from None

        data = load_dataset()
        have_docs = set(KnowledgeDoc.objects.filter(org=org).values_list("title", flat=True))
        for doc in data["docs"]:
            if doc["title"] not in have_docs:
                created = KnowledgeDoc.objects.create(org=org, title=doc["title"], content=doc["content"])
                embed_document(created.pk)  # synchronous, so the tickets below can find it

        have_tickets = set(Ticket.objects.filter(org=org).values_list("subject", flat=True))
        now = timezone.now()
        added = 0
        for i, item in enumerate(data["tickets"]):
            if item["subject"] in have_tickets:
                continue
            ticket = Ticket.objects.create(
                org=org, subject=item["subject"], body=item["body"], requester_email=SENDERS[i % len(SENDERS)]
            )
            Ticket.objects.filter(pk=ticket.pk).update(
                created_at=now - timedelta(hours=2 + i * 4)
            )  # spread over days
            process(ticket.pk)
            added += 1

        counts = {
            r["status"]: r["n"]
            for r in Ticket.objects.filter(org=org).values("status").annotate(n=Count("id"))
        }
        self.stdout.write(f"Added {added} tickets to {org.slug}. Status now: {counts}")
