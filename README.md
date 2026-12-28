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
