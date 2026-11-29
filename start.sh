#!/usr/bin/env bash
# Comando de inicialização do serviço no Render (Start Command: bash start.sh).
# Fica no repositório para que cada branch decida como sobe, sem mexer no painel.
set -euo pipefail

python manage.py migrate --no-input
python manage.py setup_access_control
python manage.py bootstrap_erp_users

exec gunicorn erp_vity_adv.wsgi:application --bind "0.0.0.0:${PORT:-8000}" --workers 2 --threads 4 --timeout 300
