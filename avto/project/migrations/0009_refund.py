# Миграция: возвраты денег ЮKassa по успешным платежам аренды
# (см. project/payments.py и POST /rental/<id>/cancel/).
# Хранит ID возврата в ЮKassa, ключ идемпотентности, сумму, валюту, статус
# и время успешного возврата.

import django.db.models.deletion
import uuid
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('project', '0008_payment'),
    ]

    operations = [
        migrations.CreateModel(
            name='Refund',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('yookassa_refund_id', models.CharField(blank=True, db_index=True, max_length=64, null=True, unique=True)),
                ('idempotence_key', models.UUIDField(default=uuid.uuid4, editable=False, unique=True)),
                ('amount', models.DecimalField(decimal_places=2, max_digits=10)),
                ('currency', models.CharField(default='RUB', max_length=3)),
                ('status', models.CharField(choices=[('pending', 'pending'), ('succeeded', 'succeeded'), ('canceled', 'canceled'), ('failed', 'failed')], db_index=True, default='pending', max_length=20)),
                ('error_message', models.TextField(blank=True, default='')),
                ('refunded_at', models.DateTimeField(blank=True, null=True)),
                ('created_date', models.DateTimeField(auto_now_add=True)),
                ('updated_date', models.DateTimeField(auto_now=True)),
                ('payment', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='refunds', to='project.payment')),
            ],
            options={
                'ordering': ['-created_date'],
            },
        ),
    ]
