import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("helpdesk", "0002_ticket_organization"),
        ("organizations", "0002_backfill_legacy_organization"),
    ]

    operations = [
        migrations.AlterField(
            model_name="ticket",
            name="organization",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="tickets",
                to="organizations.organization",
            ),
        ),
    ]
