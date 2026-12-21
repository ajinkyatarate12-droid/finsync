# Database Migrations

FinSync automatically initializes relational tables, indexes, and unique constraints on startup via `db.create_all()` in `app.py` (using `instance/finsync.db` locally or `DATABASE_URL` in production).

For schema evolution in production PostgreSQL environments, install `Flask-Migrate` (`alembic`) and run:
```bash
flask db init
flask db migrate -m "Initial FinSync schema"
flask db upgrade
```
