DATE_FROM ?= 2026-05-01
DATE_TO ?= 2026-05-02
LIMIT ?= 3
DUMP_OUTPUT ?= ./dumps/hh_analyze.dump

.PHONY: up down restart logs ps install env init-db collect-plan collect-ids fetch-plan fetch-details fetch-one run-pipeline analytics-rebuild analytics-preview system-summary dump-db restore-db

up:
	docker compose up -d

down:
	docker compose down

restart: down up

logs:
	docker compose logs -f

ps:
	docker compose ps

install:
	poetry install

env:
	@test -f .env || cp .env.example .env

init-db:
	poetry run python main.py init-db

collect-plan:
	poetry run python main.py collect-plan --date-from $(DATE_FROM) --date-to $(DATE_TO)

collect-ids:
	poetry run python main.py collect-ids --date-from $(DATE_FROM) --date-to $(DATE_TO)

fetch-plan:
	poetry run python main.py fetch-plan --limit $(LIMIT)

fetch-details:
	poetry run python main.py fetch-details --limit $(LIMIT)

fetch-one:
	@test -n "$(VACANCY_ID)" || (echo "VACANCY_ID is required: make fetch-one VACANCY_ID=133515808" && exit 1)
	poetry run python main.py fetch-one --vacancy-id $(VACANCY_ID)

run-pipeline:
	poetry run python main.py run --date-from $(DATE_FROM) --date-to $(DATE_TO) --limit $(LIMIT)

analytics-rebuild:
	poetry run python main.py analytics rebuild all

analytics-preview:
	poetry run python main.py analytics preview all --limit 20

system-summary:
	poetry run python main.py system-summary

dump-db:
	poetry run python main.py dump-postgres --output $(DUMP_OUTPUT)

restore-db:
	poetry run python main.py restore-postgres --input $(DUMP_OUTPUT) --yes
