#!/usr/bin/env bash
# Comando de inicialização do serviço no Render (Start Command: bash start.sh).
# Fica no repositório para que cada branch decida como sobe, sem mexer no painel.
set -euo pipefail

# Migrations de todos os escritórios, grupos de acesso e bootstrap do escritório inicial.
# No primeiro start após a mudança, move o banco de escritório único para o schema inicial.
python manage.py preparar_escritorios

exec gunicorn erp_vity_adv.wsgi:application --bind "0.0.0.0:${PORT:-8000}" --workers 2 --threads 4 --timeout 300
