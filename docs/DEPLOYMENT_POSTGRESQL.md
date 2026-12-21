# Cloud Deployment & PostgreSQL Synchronization Guide

FinSync uses SQLite (`instance/finsync.db`) for zero-setup local development and switches cleanly to PostgreSQL for multi-device cloud synchronization across your MacBook and Android phone.

## Environment Variables
Create a `.env` file (or set platform secrets on Render/Railway/Fly.io):
```env
FLASK_ENV=production
SECRET_KEY=<generate-long-random-secret>
DATABASE_URL=postgresql://user:password@host:5432/finsync_db
SESSION_COOKIE_SECURE=True
WTF_CSRF_ENABLED=True
```

## Security Checklist Before External Deployment
1. Never commit `.env` or `instance/finsync.db` to Git.
2. Always serve behind HTTPS so login cookies and Bearer API tokens are encrypted in transit.
3. Rotate `SECRET_KEY` and regenerate API tokens if exposed.
4. Confirm user approval before deploying to any external cloud host.
