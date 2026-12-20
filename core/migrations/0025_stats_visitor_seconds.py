from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0024_stats_excluded_ips'),
    ]

    operations = [
        migrations.AddField(
            model_name='sitesettings',
            name='stats_visitor_seconds',
            field=models.PositiveSmallIntegerField(
                default=10,
                help_text=(
                    'Заход короче этого времени — отказ. Столько секунд и дольше — посетитель. '
                    'Среднее время считается только по посетителям. От 1 до 600.'
                ),
                validators=[MinValueValidator(1), MaxValueValidator(600)],
                verbose_name='Посетитель от, секунд',
            ),
        ),
    ]
