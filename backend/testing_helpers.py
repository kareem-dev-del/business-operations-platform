from django.contrib.auth import get_user_model
from crm.models import Customer, Product
from inventory.models import StockBalance
from organizations.models import Membership, Organization
from sales.models import SalesOrder, SalesOrderItem


def get_test_organization():
    organization, _ = Organization.objects.get_or_create(
        slug="test-company",
        defaults={"name": "Test Company"},
    )
    return organization


def make_user_in_organization(username, role, organization):
    user = get_user_model().objects.create_user(
        username=username,
        password="test-password",
    )
    Membership.objects.create(organization=organization, user=user, role=role)
    return user


def make_user(username, role=None, *, superuser=False):
    User = get_user_model()
    organization = get_test_organization()
    if superuser:
        user = User.objects.create_superuser(username=username, password="test-password")
        Membership.objects.create(
            organization=organization,
            user=user,
            role=Membership.Role.OWNER,
        )
        return user
    user = User.objects.create_user(username=username, password="test-password")
    if role:
        Membership.objects.create(organization=organization, user=user, role=role)
    return user


def make_customer(*, name="Test Customer", phone="01000000000", email="customer@example.test", organization=None):
    return Customer.objects.create(
        organization=organization or get_test_organization(),
        full_name=name,
        phone=phone,
        email=email,
    )


def make_product(*, name="Test Product", sku="TEST-001", price="25.00", active=True, organization=None):
    return Product.objects.create(
        organization=organization or get_test_organization(),
        name=name,
        sku=sku,
        price=price,
        is_active=active,
    )


def make_order(*, customer, product, quantity=1, status=SalesOrder.Status.DRAFT):
    order = SalesOrder.objects.create(
        organization=customer.organization,
        customer=customer,
        status=status,
    )
    SalesOrderItem.objects.create(
        order=order,
        product=product,
        product_name=product.name,
        product_sku=product.sku,
        quantity=quantity,
        unit_price=product.price,
    )
    return order


def make_stock(product, *, on_hand, reserved=0):
    return StockBalance.objects.create(
        organization=product.organization,
        product=product,
        quantity_on_hand=on_hand,
        quantity_reserved=reserved,
    )
