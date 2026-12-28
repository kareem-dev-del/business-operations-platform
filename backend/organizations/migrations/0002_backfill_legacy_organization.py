from django.conf import settings
from django.db import migrations


TENANT_MODELS = (
    ("crm", "Customer"),
    ("crm", "Product"),
    ("sales", "SalesOrder"),
    ("inventory", "StockBalance"),
    ("inventory", "StockMovement"),
    ("billing", "Invoice"),
    ("helpdesk", "Ticket"),
    ("audit", "AuditEvent"),
)

LEGACY_ROLE_ORDER = ("manager", "sales", "inventory", "finance", "support")


def assign_legacy_data(apps, schema_editor):
    database = schema_editor.connection.alias
    Organization = apps.get_model("organizations", "Organization")
    Membership = apps.get_model("organizations", "Membership")
    User = apps.get_model(*settings.AUTH_USER_MODEL.split("."))

    tenant_models = [apps.get_model(app_label, model_name) for app_label, model_name in TENANT_MODELS]
    has_legacy_data = any(
        model.objects.using(database).filter(organization__isnull=True).exists()
        for model in tenant_models
    ) or User.objects.using(database).exists()

    if not has_legacy_data:
        return

    organization, _ = Organization.objects.using(database).get_or_create(
        slug="legacy-company",
        defaults={"name": "Existing Company"},
    )

    for model in tenant_models:
        model.objects.using(database).filter(organization__isnull=True).update(
            organization_id=organization.pk
        )

    for user in User.objects.using(database).all().iterator():
        if user.is_superuser:
            role = "owner"
        else:
            group_names = set(
                user.groups.using(database).values_list("name", flat=True)
            )
            role = next((candidate for candidate in LEGACY_ROLE_ORDER if candidate in group_names), None)

        if role:
            Membership.objects.using(database).get_or_create(
                organization_id=organization.pk,
                user_id=user.pk,
                defaults={"role": role},
            )


class Migration(migrations.Migration):
    dependencies = [
        ("organizations", "0001_initial"),
        ("crm", "0003_customer_organization_product_organization_and_more"),
        ("sales", "0002_salesorder_organization"),
        ("inventory", "0004_stockbalance_organization_stockmovement_organization"),
        ("billing", "0002_invoice_organization"),
        ("helpdesk", "0002_ticket_organization"),
        ("audit", "0002_auditevent_organization"),
    ]

    operations = [
        migrations.RunPython(assign_legacy_data, migrations.RunPython.noop),
    ]
