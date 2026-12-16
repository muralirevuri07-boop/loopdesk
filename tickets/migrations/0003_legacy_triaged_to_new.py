from django.db import migrations


def triaged_to_new(apps, schema_editor):
    apps.get_model("tickets", "Ticket").objects.filter(status="triaged").update(status="new")


class Migration(migrations.Migration):
    dependencies = [("tickets", "0002_alter_ticket_status")]
    operations = [migrations.RunPython(triaged_to_new, migrations.RunPython.noop)]
