"""The words code writes on a food site, per language. A language not here is not built with this design."""

_KEYS = ("menu", "about", "visit", "see_menu", "full_menu", "highlights", "hours", "address", "map", "contact", "call",
         "email", "skip", "photos", "home", "pages", "gallery")
_T = {
    "en": ("Menu", "About", "Visit", "See the menu", "The full menu", "From the menu", "Opening hours", "Address", "Open the map", "Contact", "Call", "Email", "Skip to content", "Example photos", "Home", "Main menu", "Gallery"),
    "de": ("Karte", "Über uns", "Besuch", "Zur Karte", "Die ganze Karte", "Aus der Karte", "Öffnungszeiten", "Adresse", "Karte öffnen", "Kontakt", "Anrufen", "E-Mail", "Zum Inhalt", "Beispielfotos", "Start", "Hauptmenü", "Galerie"),
    "ru": ("Меню", "О нас", "Адрес и часы", "Смотреть меню", "Всё меню", "Из меню", "Часы работы", "Адрес", "Открыть карту", "Контакты", "Позвонить", "Почта", "К содержимому", "Фото для примера", "Главная", "Главное меню", "Галерея"),
    "uk": ("Меню", "Про нас", "Адреса й години", "Дивитися меню", "Усе меню", "З меню", "Години роботи", "Адреса", "Відкрити карту", "Контакти", "Подзвонити", "Пошта", "До вмісту", "Фото для прикладу", "Головна", "Головне меню", "Галерея"),
    "hy": ("Մենյու", "Մեր մասին", "Այցելել", "Տեսնել մենյուն", "Ամբողջ մենյուն", "Մենյուից", "Աշխատանքային ժամեր", "Հասցե", "Բացել քարտեզը", "Կապ", "Զանգել", "Գրել", "Անցնել բովանդակությանը", "Լուսանկարներն օրինակ են", "Գլխավոր", "Գլխավոր մենյու", "Պատկերասրահ"),
    "fa": ("منو", "درباره‌ی ما", "آدرس و ساعت", "دیدن منو", "منوی کامل", "از منوی ما", "ساعت کار", "نشانی", "باز کردن نقشه", "تماس", "تماس بگیرید", "ایمیل", "رفتن به متن", "عکس‌ها نمونه‌اند", "خانه", "منوی اصلی", "گالری"),
    "ar": ("القائمة", "من نحن", "زورونا", "شاهد القائمة", "القائمة كاملة", "من القائمة", "ساعات العمل", "العنوان", "افتح الخريطة", "تواصل", "اتصل", "البريد", "انتقل إلى المحتوى", "الصور أمثلة", "الرئيسية", "القائمة الرئيسية", "معرض الصور"),
    "es": ("Carta", "Nosotros", "Visítanos", "Ver la carta", "La carta completa", "De la carta", "Horario", "Dirección", "Abrir el mapa", "Contacto", "Llamar", "Correo", "Ir al contenido", "Fotos de ejemplo", "Inicio", "Menú principal", "Galería"),
    "fr": ("Carte", "À propos", "Nous trouver", "Voir la carte", "Toute la carte", "À la carte", "Horaires", "Adresse", "Ouvrir le plan", "Contact", "Appeler", "E-mail", "Aller au contenu", "Photos d’exemple", "Accueil", "Menu principal", "Galerie"),
    "pt": ("Menu", "Sobre nós", "Visite-nos", "Ver o menu", "O menu completo", "Do menu", "Horário", "Morada", "Abrir o mapa", "Contacto", "Ligar", "E-mail", "Ir para o conteúdo", "Fotos de exemplo", "Início", "Menu principal", "Galeria"),
    "it": ("Menù", "Chi siamo", "Dove siamo", "Guarda il menù", "Il menù completo", "Dal menù", "Orari", "Indirizzo", "Apri la mappa", "Contatti", "Chiama", "Email", "Vai al contenuto", "Foto di esempio", "Home", "Menu principale", "Galleria"),
    "tr": ("Menü", "Hakkımızda", "Ziyaret", "Menüyü gör", "Tüm menü", "Menüden", "Çalışma saatleri", "Adres", "Haritayı aç", "İletişim", "Ara", "E-posta", "İçeriğe geç", "Örnek fotoğraflar", "Ana sayfa", "Ana menü", "Galeri"),
}
RTL = ("fa", "ar")


def code(language: str) -> str:
    return (language or "en").split("-")[0].lower()


def supports(language: str) -> bool:
    return code(language) in _T


def words(language: str) -> dict[str, str]:
    return dict(zip(_KEYS, _T.get(code(language), _T["en"])))
