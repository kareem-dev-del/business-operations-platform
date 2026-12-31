# Business Operations Platform

مساحة مشروع تعليمي مستقل لبناء نظام أعمال صغير بجودة قريبة من شغل الشركات. الاسم مؤقت، والهدف أن نفهم قرارات المنتج والتصميم والتنفيذ، مش أن ننسخ كودًا جاهزًا.

## الفكرة

منصة SaaS متعددة الشركات لـCRM وERP مبسط. كل شركة تدير مستخدميها وبياناتها المعزولة، وتتابع العميل المحتمل، عرض السعر، طلب البيع، المخزون، الفاتورة، والدفع في مسار واحد واضح. متجر الإلكترونيات هو بيانات العرض التجريبية، لا حد المنتج النهائي.

## من أين نبدأ؟

1. [وثيقة المنتج والنطاق](docs/01-product-brief.md)
2. [مراحل التنفيذ](docs/02-roadmap.md)
3. [التصميم والجودة](docs/03-architecture-and-quality.md)
4. [طريقة التعلّم والعمل](docs/04-learning-workflow.md)
5. [مسودة System Design](docs/05-system-design.md)

## المبدأ

نثبت المتطلبات والقرارات في الوثائق أولًا. بعد مراجعتها والاتفاق عليها، نبدأ المرحلة الأولى في مستودع مستقل عن SmartDrop.

## Continuous Integration

GitHub Actions runs the backend pipeline on every push and pull request. It starts a disposable PostgreSQL 16 service, installs the pinned dependencies, runs Django's system check, checks that model changes have migrations, and runs the test suite against PostgreSQL.

The local command `python manage.py test --settings=config.test_settings` uses an in-memory SQLite database for quick feedback. CI uses PostgreSQL so transaction and database behavior are checked against the same database family used by the application.

## Company registration and tenant selection

`POST /api/v1/organizations/register/` creates a company and its first owner. Authenticated API requests automatically use the user's only active company membership. If the user belongs to multiple companies, send the selected membership's ID in the `X-Organization-ID` header. The server verifies membership before reading or changing tenant data.

The owner can list and manage roles for current company memberships with `/api/v1/organizations/members/`. Deactivating a membership removes that user's access to this company's data without deleting the account or memberships in other companies. Owners can create, list, and revoke seven-day invitations with `/api/v1/organizations/invitations/`; acceptance creates a new account or joins an existing signed-in user whose email matches. Invitation tokens are returned only when created and only their hashes are stored. Email delivery is not wired yet, so the owner shares the one-time token manually for now. See `api-requests/organization-members.http` and `api-requests/organization-invitations.http` for sample requests.

## CRM leads

Leads are potential customers tracked before they become customer records. Sales and managers can create, list, search, filter, and update leads through `/api/v1/leads/`. A lead must have a phone number or email address. Its pipeline status starts at `new` and can be updated to `contacted`, `qualified`, or `lost`. A qualified lead with a phone number can be converted using `/api/v1/leads/{id}/convert/`; conversion creates and links one customer atomically. See `api-requests/crm-leads.http` for sample requests.

## Sales quotations

Sales and managers can create and edit draft quotations using `/api/v1/sales/quotations/`; sales, managers, and finance can list and read them. Sent quotations are immutable. Workflow actions send, accept, reject, or expire a quotation. An accepted quotation can be converted into one draft sales order; repeating conversion returns the existing order. Quotation and sales-order items preserve product name, SKU, and price at the time of the proposal. See `api-requests/sales-quotations.http` for sample requests.

## Order-to-cash workflow

The current API supports a complete operational path: sales creates, sends, and accepts a quotation; converts it to a sales order; confirms the order to reserve stock; inventory fulfills it; finance issues an invoice and records payments. Roles change at the inventory and finance steps. Retrying confirmation, fulfillment, or invoice issuance returns the current existing record without repeating stock or invoice side effects. Each payment request requires a unique idempotency key; retrying the same key and payload returns the original payment instead of charging the invoice twice. The walkthrough in `api-requests/order-to-cash.http` and `OrderToCashApiWorkflowTests` exercise this path across modules.

## Invoice voids and refunds

Finance can void an unpaid issued invoice with a required reason. Invoices that have ever received a payment cannot be voided, even after a full refund; this preserves the accounting trail. Refunds are recorded against a specific payment, require a reason and idempotency key, and cannot exceed that payment's unrefunded amount. Invoice balances and finance overview reports show net payments after refunds. See `api-requests/invoice-void-refunds.http` and `billing.tests` for examples and rules.

## Sales performance report

Sales, finance, and managers can read `/api/v1/reports/sales/performance/` with required inclusive `start_date` and `end_date` query parameters and an optional order `status`. It returns order count, total order-item snapshot value, average order value, and a breakdown by order status, scoped to the active company. The amount is the value of sales orders; it does not mean invoices were paid. See `api-requests/sales-performance-report.http` for requests.

## Procurement and purchase orders

Inventory and managers can manage company suppliers, create draft purchase orders, submit them, and record partial or complete receipts through `/api/v1/procurement/`. Each received quantity creates a stock movement and updates the balance within the purchase-order transaction. Receipt requests are idempotent, reject quantities above the remaining ordered amount, and keep product name, SKU, and unit-cost snapshots. Finance can read suppliers and purchase orders. See `api-requests/procurement.http` for the workflow.

## Accounts payable

Finance can issue one supplier bill after a purchase order is fully received, or after a partially received order is cancelled. The bill snapshots only received quantities and their purchase-order costs. Partial payments update the bill's payable balance, each payment requires an idempotency key, and overpayment is rejected. The finance overview includes supplier bills, payments made, and accounts payable. See `api-requests/supplier-bills.http` for the workflow.
