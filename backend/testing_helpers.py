from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group

from crm.models import Customer, Product
from inventory.models import StockBalance
from sales.models import SalesOrder, SalesOrderItem


def make_user(username, role=None, *, superuser=False):
    User = get_user_model()
    if superuser:
        return User.objects.create_superuser(username=username, password="test-password")
    user = User.objects.create_user(username=username, password="test-password")
    if role:
        group, _ = Group.objects.get_or_create(name=role)
        user.groups.add(group)
    return user


def make_customer(*, name="Test Customer", phone="01000000000", email="customer@example.test"):
    return Customer.objects.create(full_name=name, phone=phone, email=email)


def make_product(*, name="Test Product", sku="TEST-001", price="25.00", active=True):
    return Product.objects.create(name=name, sku=sku, price=price, is_active=active)


def make_order(*, customer, product, quantity=1, status=SalesOrder.Status.DRAFT):
    order = SalesOrder.objects.create(customer=customer, status=status)
    SalesOrderItem.objects.create(
        order=order,
        product=product,
        quantity=quantity,
        unit_price=product.price,
    )
    return order


def make_stock(product, *, on_hand, reserved=0):
    return StockBalance.objects.create(
        product=product,
        quantity_on_hand=on_hand,
        quantity_reserved=reserved,
    )
