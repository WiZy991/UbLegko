from django.contrib import admin
from django.shortcuts import redirect

from .models import City, SiteSettings


@admin.register(City)
class CityAdmin(admin.ModelAdmin):
    list_display = ('name', 'note', 'region', 'is_default', 'is_active', 'sort_order')
    list_editable = ('is_default', 'is_active', 'sort_order')
    list_filter = ('is_active', 'region', 'is_default')
    search_fields = ('name', 'region', 'note')


@admin.register(SiteSettings)
class SiteSettingsAdmin(admin.ModelAdmin):
    fieldsets = (
        ('Бренд', {'fields': ('brand_name', 'slogan', 'tagline', 'company_name')}),
        ('Контакты', {'fields': ('phone', 'email', 'order_email', 'city', 'address', 'full_address')}),
        ('Прочее', {'fields': ('working_hours', 'inn', 'ogrn', 'max_channel_url', 'stain_help_auto_modal')}),
        ('Оформление сайта', {'fields': ('new_year_enabled',)}),
        (
            'Защита от роботов (DDoS)',
            {
                'fields': ('ddos_rate_limit_hits', 'ddos_rate_window_seconds'),
                'description': (
                    'Если с одного IP приходит столько хитов за указанное число секунд — '
                    'IP блокируется на 1 час.'
                ),
            },
        ),
        (
            'Список IP',
            {
                'fields': ('stats_excluded_ips',),
                'description': (
                    'Эти IP не попадают в статистику сайта: заходы, просмотры карточек, '
                    'отказы, посетители, среднее время и «сейчас на сайте».'
                ),
            },
        ),
        (
            'Бегущая строка',
            {
                'fields': ('ticker_text', 'ticker_font', 'ticker_font_size', 'ticker_speed_seconds'),
                'description': 'Текст едет по синей полосе под шапкой. Пустой текст строку скрывает.',
            },
        ),
    )

    def get_form(self, request, obj=None, **kwargs):
        form = super().get_form(request, obj, **kwargs)
        text = form.base_fields.get('ticker_text')
        if text is not None:
            text.widget.attrs.update({
                'rows': 8,
                'style': 'width: 100%; max-width: 100%; box-sizing: border-box;',
            })
        speed = form.base_fields.get('ticker_speed_seconds')
        if speed is not None:
            speed.widget.attrs.update({'min': 4, 'max': 1000})
        size = form.base_fields.get('ticker_font_size')
        if size is not None:
            size.widget.attrs.update({'min': 12, 'max': 72})
        excluded = form.base_fields.get('stats_excluded_ips')
        if excluded is not None:
            excluded.widget.attrs.update({
                'rows': 8,
                'style': 'width: 100%; max-width: 100%; box-sizing: border-box;',
                'placeholder': 'Один IP в строке',
            })
        return form

    def has_add_permission(self, request):
        return not SiteSettings.objects.exists()

    def has_delete_permission(self, request, obj=None):
        return False

    def changelist_view(self, request, extra_context=None):
        settings_obj = SiteSettings.load()
        return redirect('admin:core_sitesettings_change', settings_obj.pk)
