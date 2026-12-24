.PHONY: up down logs migrate seed activate psql redis-cli backup restore smoke typecheck clean

up:
	docker compose up -d --build
	@echo "AetherSchedule: http://localhost:8080 (Mailpit UI: http://localhost:8025)"

down:
	docker compose down

logs:
	docker compose logs -f --tail=100

migrate:
	docker compose exec django python manage.py migrate

seed:
	docker compose exec django python manage.py seed_data

activate:
	docker compose exec django python manage.py activate_system --yes

psql:
	docker compose exec postgres psql -U aether -d aether

redis-cli:
	docker compose exec redis redis-cli

backup:
	./scripts/pg_backup.sh

restore:
	./scripts/pg_restore.sh $(BACKUP)

# Needs a live Postgres on the /tmp/pgfull socket (port 5433) and fakeredis
# (pip install fakeredis) — the script connects to an already-running database.
smoke:
	python3 scripts/devplatform_smoke.py

typecheck:
	cd frontend && npm run typecheck
	# (the operator console was retired in V5 — everything runs in the Django admin)

clean:
	docker compose down -v
