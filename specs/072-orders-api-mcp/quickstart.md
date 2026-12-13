# Quickstart: validating 072

## Automated

From the worktree, with the main checkout's virtualenv (worktrees have none):

```bash
PATH="$HOME/.pyenv/versions/3.13.12/bin:$PATH" ~/GIT/workshop-inventory-tracking/venv/bin/nox -s tests
PATH="$HOME/.pyenv/versions/3.13.12/bin:$PATH" ~/GIT/workshop-inventory-tracking/venv/bin/nox -s e2e   # detached; ~20 min
```

What proves what:

| Claim | Test |
|---|---|
| SC-001 triggering workflow over MCP only | `tests/unit/test_mcp_order_workflow.py` |
| SC-002 all-or-nothing create / add-lines / receive | `tests/unit/test_order_api_service.py` |
| SC-003 retried create refused | same |
| SC-004 existing receiving unchanged | existing `test_order_receive.py`, `test_bulk_receive.py`, `test_order_bulk_receive.py` and the 041 tests, unmodified |
| SC-005 CSRF | `tests/unit/test_api_csrf_072.py` (CSRF enabled) |
| SC-006 reorder shown in UI | `tests/e2e/test_order_details_072.py` (attachment order on the product page) |
| SC-007 migration | below |

## Migration round trip (MariaDB)

```bash
DATABASE_URL=mysql+pymysql://... python manage.py db upgrade
DATABASE_URL=mysql+pymysql://... python manage.py db downgrade b1a0c0d10011
DATABASE_URL=mysql+pymysql://... python manage.py db upgrade
```

The e2e suite's MariaDB container runs `upgrade` from scratch, which covers the
upgrade half on every e2e run.

## Manual over MCP (optional)

With the app running, `claude mcp add --transport http workshop-inventory
http://localhost:5000/mcp`, then ask the assistant to: add two products; record an order
for them with a total, shipping and a bundle; attach an image URL to one; get the order;
receive line 1 with count 10 at location "Shelf A"; receive the rest; list orders with
status complete.
