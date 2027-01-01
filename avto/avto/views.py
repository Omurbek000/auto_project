# Служебные представления уровня проекта (health-check для деплоя)

from django.db import connection
from django.db.utils import DatabaseError
from django.http import JsonResponse


# Проверка живости приложения и доступности БД.
# Используется healthcheck в docker-compose.prod.yml и балансировщиками.
# На /health/ отключён HTTPS-редирект (SECURE_REDIRECT_EXEMPT), чтобы
# внутренняя проверка контейнера работала по HTTP.
def health_check(request):
    try:
        with connection.cursor() as cursor:
            cursor.execute('SELECT 1')
            cursor.fetchone()
    except DatabaseError:
        return JsonResponse(
            {'status': 'error', 'database': 'unavailable'},
            status=503,
        )

    return JsonResponse({'status': 'ok', 'database': 'ok'})
