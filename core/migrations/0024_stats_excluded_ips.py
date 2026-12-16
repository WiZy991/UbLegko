from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0023_new_year_enabled'),
    ]

    operations = [
        migrations.AddField(
            model_name='sitesettings',
            name='stats_excluded_ips',
            field=models.TextField(
                blank=True,
                default='',
                help_text=(
                    'По одному IP в строке. Эти адреса не входят в заходы, просмотры карточек, '
                    'отказы, посетителей, среднее время и «сейчас на сайте».'
                ),
                verbose_name='Список IP',
            ),
        ),
        migrations.AddField(
            model_name='sitepresence',
            name='ip_address',
            field=models.GenericIPAddressField(blank=True, null=True, verbose_name='IP'),
        ),
        migrations.AddField(
            model_name='productpageview',
            name='ip_address',
            field=models.GenericIPAddressField(blank=True, db_index=True, null=True, verbose_name='IP'),
        ),
    ]
