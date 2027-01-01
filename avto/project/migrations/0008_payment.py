# Миграция: платежи ЮKassa, привязанные к аренде (см. project/payments.py).
# Хранит ID платежа в ЮKassa, ключ идемпотентности, сумму, валюту, статус,
# ссылку на оплату и время успешной оплаты.

import django.db.models.deletion
import uuid
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('project', '0007_alter_car_location_alter_rental_status'),
    ]

    operations = [
        migrations.CreateModel(
            name='Payment',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('yookassa_payment_id', models.CharField(blank=True, db_index=True, max_length=64, null=True, unique=True)),
                ('idempotence_key', models.UUIDField(default=uuid.uuid4, editable=False, unique=True)),
                ('amount', models.DecimalField(decimal_places=2, max_digits=10)),
                ('currency', models.CharField(default='RUB', max_length=3)),
                ('status', models.CharField(choices=[('pending', 'pending'), ('waiting_for_capture', 'waiting_for_capture'), ('succeeded', 'succeeded'), ('canceled', 'canceled'), ('failed', 'failed')], db_index=True, default='pending', max_length=24)),
                ('confirmation_url', models.URLField(blank=True, default='', max_length=1000)),
                ('error_message', models.TextField(blank=True, default='')),
                ('paid_at', models.DateTimeField(blank=True, null=True)),
                ('created_date', models.DateTimeField(auto_now_add=True)),
                ('updated_date', models.DateTimeField(auto_now=True)),
                ('rental', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='payments', to='project.rental')),
            ],
            options={
                'ordering': ['-created_date'],
            },
        ),
    ]
