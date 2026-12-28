import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("sales", "0002_salesorder_organization"),
        ("organizations", "0002_backfill_legacy_organization"),
    ]

    operations = [
        migrations.AlterField(
            model_name="salesorder",
            name="organization",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="sales_orders",
                to="organizations.organization",
            ),
        ),
    ]
