# Quickstart: validating Token-less Multipart Attachment Upload

## Automated

```bash
nox -s tests -- tests/unit/test_api_csrf_072.py
nox -s tests
nox -s e2e        # detached; about 20 minutes
```

| Criterion | Where |
|---|---|
| SC-002, SC-003 | `tests/unit/test_api_csrf_072.py::TestJsonWritesNeedNoToken::test_attachment_routes` (CSRF enabled; fails with 400 before the change) |
| SC-004 | `tests/unit/test_api_csrf_072.py::TestFormsStillRefuseWithoutAToken` |
| FR-006 | `tests/unit/test_api_csrf_072.py`, the item photo multipart case |
| Product page upload | `tests/e2e/test_product_attachments.py` |

## By hand (SC-001, SC-005)

Against a running instance, with a product id and a real PDF:

```bash
curl -F "file=@datasheet.pdf" http://localhost:5000/api/products/42/attachments
```

Expect 201 and a body whose `results[0].outcome` is `stored`. Running it again answers
200 with `duplicate`. `GET /api/products/42/attachments` lists the file once.
