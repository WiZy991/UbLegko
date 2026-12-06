from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0022_ticker_font_arial_black'),
    ]

    operations = [
        migrations.AddField(
            model_name='sitesettings',
            name='new_year_enabled',
            field=models.BooleanField(
                default=True,
                help_text='Картинки в шапке сайта и снег',
                verbose_name='Новогоднее оформление',
            ),
        ),
    ]
