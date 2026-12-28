import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("inventory", "0004_stockbalance_organization_stockmovement_organization"),
        ("organizations", "0002_backfill_legacy_organization"),
    ]

    operations = [
        migrations.AlterField(
            model_name="stockbalance",
            name="organization",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="stock_balances",
                to="organizations.organization",
            ),
        ),
        migrations.AlterField(
            model_name="stockmovement",
            name="organization",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="stock_movements",
                to="organizations.organization",
            ),
        ),
    ]
