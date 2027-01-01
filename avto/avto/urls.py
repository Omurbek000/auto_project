"""
URL configuration for avto project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/5.2/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from django.contrib import admin
from django.urls import path, include, re_path
from django.conf import settings
from django.conf.urls.static import static
from django.http import Http404
from drf_yasg import openapi
from rest_framework import permissions
from drf_yasg.views import get_schema_view

from .views import health_check

schema_view = get_schema_view(
    openapi.Info(
        title="Avto API",
        default_version='v1',
        description="API for car rental platform",
    ),
    public=True,
    permission_classes=(permissions.AllowAny,),
)


# Swagger доступен только при ENABLE_API_DOCS=True (по умолчанию = DEBUG).
# На проде документация закрыта, чтобы не раскрывать все эндпоинты.
def api_docs_view(request):
    if not settings.ENABLE_API_DOCS:
        raise Http404('Документация API отключена')
    return schema_view.with_ui('swagger', cache_timeout=0)(request)


urlpatterns = [
    # ВАЖНО: include проекта идёт ДО admin.site.urls.
    # Иначе админ-эндпоинты API (/admin/users/, /admin/analytics/) будут
    # перехватываться админкой Django и возвращать 404.
    path('health/', health_check, name='health'),
    path('', include('project.urls')),
    path(settings.DJANGO_ADMIN_URL, admin.site.urls),
    path('docs/', api_docs_view, name='schema-swagger-ui'),
] + static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
