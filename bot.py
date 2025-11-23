import os
import time
import requests
import logging
import logging.handlers
import json
import random
import hashlib
import asyncio
import aiohttp
import cachetools
from datetime import datetime, timedelta
from dotenv import load_dotenv
from pathlib import Path
import io
import base64
from functools import lru_cache
from threading import Lock
from urllib.parse import urlencode, quote

# Загружаем переменные окружения
load_dotenv()


# ==================== КОНФИГУРАЦИЯ ====================
class Config:
    """Конфигурация приложения"""

    # Основные настройки
    BOT_TOKEN = os.getenv('BOT_TOKEN', '8595814491:AAEnY6UVFx2SH5UvatONvBbTnhaVDSlqiX0')
    BOT_USERNAME = os.getenv('BOT_USERNAME', '')

    # API ключи
    WEATHER_API_KEY = os.getenv('WEATHER_API_KEY', '58f0e91b1db1e837a33718977f8e16f5')
    UNSPLASH_API_KEY = os.getenv('UNSPLASH_API_KEY', '')

    # Настройки логирования
    LOG_LEVEL = os.getenv('LOG_LEVEL', 'INFO')
    LOG_FILE = os.getenv('LOG_FILE', 'bot_production.log')

    # Настройки безопасности
    ADMIN_IDS = list(map(int, os.getenv('ADMIN_IDS', '').split(','))) if os.getenv('ADMIN_IDS') else []
    ALLOWED_USERS = list(map(int, os.getenv('ALLOWED_USERS', '').split(','))) if os.getenv('ALLOWED_USERS') else []

    # Настройки бота
    MAX_MESSAGE_LENGTH = 4000
    REQUEST_TIMEOUT = 30
    POLLING_TIMEOUT = 25

    # Популярные города для клавиатуры
    POPULAR_CITIES = [
        ["Москва", "Санкт-Петербург", "Сочи"],
        ["Екатеринбург", "Новосибирск", "Казань"],
        ["Краснодар", "Владивосток", "Калининград"]
    ]

    # API endpoints
    PICSUM_API_URL = "https://picsum.photos"
    PICSUM_LIST_URL = "https://picsum.photos/v2/list"
    UNSPLASH_API_URL = "https://api.unsplash.com/photos/random"
    UNSPLASH_SEARCH_URL = "https://api.unsplash.com/search/photos"
    DOG_API_URL = "https://dog.ceo/api/breeds/image/random"
    CAT_API_URL = "https://api.thecatapi.com/v1/images/search"

    # Размеры изображений
    IMAGE_SIZES = {
        'small': {'width': 400, 'height': 300},
        'medium': {'width': 800, 'height': 600},
        'large': {'width': 1200, 'height': 900},
        'original': {'width': 1920, 'height': 1080}
    }

    # Категории для случайных картинок
    CATEGORIES = {
        'nature': ['forest', 'mountain', 'ocean', 'sunset', 'landscape', 'waterfall'],
        'animals': ['dog', 'cat', 'wildlife', 'bird', 'animal'],
        'technology': ['computer', 'phone', 'tech', 'gadget', 'electronic'],
        'food': ['food', 'meal', 'dessert', 'cuisine'],
        'travel': ['travel', 'city', 'architecture', 'building']
    }

    # Настройки кэширования
    CACHE_TTL = timedelta(minutes=10)
    MAX_CACHE_SIZE = 1000

    @classmethod
    def validate(cls):
        """Проверяет обязательные настройки"""
        if not cls.BOT_TOKEN:
            raise ValueError("❌ BOT_TOKEN не установлен в .env файле")

        # Проверяем формат токена
        if not cls.BOT_TOKEN.replace(':', '').replace('_', '').replace('-', '').isalnum():
            raise ValueError("❌ Неверный формат BOT_TOKEN")

        return True


# ==================== ЛОГИРОВАНИЕ ====================
def setup_logging():
    """Настраивает систему логирования"""
    logger = logging.getLogger('telegram_bot')
    logger.setLevel(getattr(logging, Config.LOG_LEVEL))

    formatter = logging.Formatter(
        '%(asctime)s - %(name)s - %(levelname)s - [%(filename)s:%(lineno)d] - %(message)s'
    )

    # Создаем директорию для логов если не существует
    log_path = Path(Config.LOG_FILE)
    log_path.parent.mkdir(parents=True, exist_ok=True)

    file_handler = logging.handlers.RotatingFileHandler(
        Config.LOG_FILE,
        maxBytes=10 * 1024 * 1024,
        backupCount=5,
        encoding='utf-8'
    )
    file_handler.setFormatter(formatter)

    console_handler = logging.StreamHandler()
    console_handler.setFormatter(formatter)

    logger.addHandler(file_handler)
    logger.addHandler(console_handler)

    return logger


logger = setup_logging()


# ==================== БЕЗОПАСНОСТЬ ====================
class SecurityManager:
    """Управление безопасностью и правами доступа"""

    @staticmethod
    def is_admin(user_id: int) -> bool:
        return user_id in Config.ADMIN_IDS

    @staticmethod
    def is_user_allowed(user_id: int) -> bool:
        if not Config.ALLOWED_USERS:
            return True
        return user_id in Config.ALLOWED_USERS

    @staticmethod
    def can_use_bot(user_id: int) -> bool:
        return SecurityManager.is_admin(user_id) or SecurityManager.is_user_allowed(user_id)


security = SecurityManager()


# ==================== РАСШИРЕННЫЙ СЕРВИС ПОИСКА КАРТИНОК ====================
class AdvancedImageSearchService:
    """Улучшенный сервис для поиска картинок с кэшированием и асинхронными запросами"""

    def __init__(self):
        self.search_history = {}
        self.user_search_sessions = {}
        self.viewed_images = {}  # История просмотренных картинок по пользователям
        self.image_cache = cachetools.TTLCache(maxsize=Config.MAX_CACHE_SIZE, ttl=Config.CACHE_TTL.total_seconds())
        self.request_lock = Lock()
        self.session = requests.Session()

        # Настройка сессии для лучшей производительности
        self.session.headers.update({
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36'
        })

    def _get_cache_key(self, query: str, index: int) -> str:
        """Генерирует ключ кэша для запроса"""
        return hashlib.md5(f"{query}_{index}".encode()).hexdigest()

    def _make_request(self, url: str, params: dict = None, headers: dict = None,
                      timeout: int = 10) -> requests.Response:
        """Безопасный метод для выполнения HTTP запросов"""
        try:
            with self.request_lock:
                response = self.session.get(url, params=params, headers=headers, timeout=timeout)
                response.raise_for_status()
                return response
        except requests.exceptions.RequestException as e:
            logger.error(f"Ошибка запроса к {url}: {e}")
            raise

    def add_to_viewed_history(self, user_id: int, image_data: dict):
        """Добавляет картинку в историю просмотров пользователя"""
        if user_id not in self.viewed_images:
            self.viewed_images[user_id] = []

        # Ограничиваем историю 50 последними картинками
        if len(self.viewed_images[user_id]) >= 50:
            self.viewed_images[user_id].pop(0)

        self.viewed_images[user_id].append({
            'url': image_data.get('url', ''),
            'title': image_data.get('title', 'Без названия'),
            'photographer': image_data.get('photographer', 'Неизвестный автор'),
            'source': image_data.get('source', 'Неизвестный источник'),
            'category': image_data.get('category', 'random'),
            'size': image_data.get('size', 'medium'),
            'viewed_at': datetime.now().isoformat()
        })

    def get_viewed_history(self, user_id: int, limit: int = 10) -> list:
        """Возвращает историю просмотренных картинок пользователя"""
        if user_id not in self.viewed_images:
            return []
        return self.viewed_images[user_id][-limit:]

    def add_to_history(self, user_id: int, query: str, results_count: int):
        """Добавляет запрос в историю пользователя"""
        if user_id not in self.search_history:
            self.search_history[user_id] = []

        # Ограничиваем историю 20 последними запросами
        if len(self.search_history[user_id]) >= 20:
            self.search_history[user_id].pop(0)

        self.search_history[user_id].append({
            'query': query,
            'results_count': results_count,
            'searched_at': datetime.now().isoformat()
        })

    def get_user_history(self, user_id: int, limit: int = 10) -> list:
        """Возвращает историю поиска пользователя"""
        if user_id not in self.search_history:
            return []
        return self.search_history[user_id][-limit:]

    def save_search_session(self, user_id: int, query: str, images: list):
        """Сохраняет сессию поиска с уникальными изображениями"""
        self.user_search_sessions[user_id] = {
            'query': query,
            'images': images,
            'used_indices': set(),  # Индексы уже показанных изображений
            'created_at': datetime.now().isoformat(),
            'session_id': hashlib.md5(f"{user_id}_{datetime.now().timestamp()}".encode()).hexdigest()
        }

    def get_next_unique_image(self, user_id: int) -> dict:
        """Получает следующее уникальное изображение из сессии"""
        if user_id not in self.user_search_sessions:
            return {'success': False, 'error': 'Сессия поиска не найдена'}

        session = self.user_search_sessions[user_id]
        images = session['images']
        used_indices = session['used_indices']

        # Находим неиспользованные индексы
        available_indices = set(range(len(images))) - used_indices

        if not available_indices:
            return {'success': False, 'error': 'Больше нет уникальных картинок'}

        # Выбираем случайный неиспользованный индекс
        next_index = random.choice(list(available_indices))
        used_indices.add(next_index)

        return {
            'success': True,
            'data': {
                'image': images[next_index],
                'query': session['query'],
                'current': len(used_indices),
                'total': len(images),
                'remaining': len(available_indices) - 1,
                'session_id': session['session_id']
            }
        }

    def get_random_picsum_image(self, size: str = 'medium') -> dict:
        """Получает случайное изображение с Picsum"""
        try:
            size_config = Config.IMAGE_SIZES.get(size, Config.IMAGE_SIZES['medium'])
            width = size_config['width']
            height = size_config['height']

            # Генерируем уникальный URL с временной меткой
            timestamp = int(time.time())

            # Пробуем получить информацию об изображении
            try:
                img_id = random.randint(1, 1000)
                info_response = self._make_request(f"{Config.PICSUM_API_URL}/id/{img_id}/info", timeout=5)

                if info_response.status_code == 200:
                    img_data = info_response.json()
                    image_url = f"{Config.PICSUM_API_URL}/id/{img_data['id']}/{width}/{height}?{timestamp}"

                    return {
                        'success': True,
                        'data': {
                            'url': image_url,
                            'title': f"Случайное изображение от {img_data.get('author', 'Unknown')}",
                            'photographer': img_data.get('author', 'Неизвестный автор'),
                            'source': 'Picsum Photos',
                            'image_id': img_data['id'],
                            'width': width,
                            'height': height,
                            'size': size,
                            'category': 'random'
                        }
                    }
            except:
                pass

            # Fallback - просто случайное изображение
            image_url = f"{Config.PICSUM_API_URL}/{width}/{height}?{timestamp}"

            return {
                'success': True,
                'data': {
                    'url': image_url,
                    'title': "Случайное изображение",
                    'photographer': 'Picsum Photos',
                    'source': 'Picsum Photos',
                    'image_id': f"random_{timestamp}",
                    'width': width,
                    'height': height,
                    'size': size,
                    'category': 'random'
                }
            }

        except Exception as e:
            logger.error(f"Ошибка получения случайного изображения Picsum: {e}")
            return self._get_fallback_images("random", 1, size)

    def get_unsplash_image(self, category: str = 'random', size: str = 'medium') -> dict:
        """Получает случайное изображение с Unsplash"""
        try:
            if not Config.UNSPLASH_API_KEY:
                return {'success': False, 'error': 'Unsplash API ключ не установлен'}

            size_config = Config.IMAGE_SIZES.get(size, Config.IMAGE_SIZES['medium'])

            params = {
                'client_id': Config.UNSPLASH_API_KEY,
                'w': size_config['width'],
                'h': size_config['height'],
                'fit': 'crop'
            }

            # Добавляем категорию если указана
            if category != 'random' and category in Config.CATEGORIES:
                query = random.choice(Config.CATEGORIES[category])
                params['query'] = query

            response = self._make_request(Config.UNSPLASH_API_URL, params=params, timeout=10)
            data = response.json()

            image_data = {
                'url': data['urls']['regular'],
                'title': data.get('description', data.get('alt_description', 'Без названия')),
                'photographer': data['user']['name'],
                'photographer_url': data['user']['links']['html'],
                'source': 'Unsplash',
                'image_id': data['id'],
                'width': data['width'],
                'height': data['height'],
                'size': size,
                'category': category
            }

            return {'success': True, 'data': image_data}

        except Exception as e:
            logger.error(f"Ошибка получения изображения с Unsplash: {e}")
            return self.get_random_picsum_image(size)

    def get_dog_image(self, size: str = 'medium') -> dict:
        """Получает случайное изображение собаки"""
        try:
            response = self._make_request(Config.DOG_API_URL, timeout=10)
            data = response.json()

            image_data = {
                'url': data['message'],
                'title': "Случайная собака",
                'photographer': 'Dog API',
                'source': 'Dog CEO API',
                'image_id': hashlib.md5(data['message'].encode()).hexdigest(),
                'width': 500,
                'height': 500,
                'size': size,
                'category': 'animals'
            }

            return {'success': True, 'data': image_data}

        except Exception as e:
            logger.error(f"Ошибка получения изображения собаки: {e}")
            return self.get_random_picsum_image(size)

    def get_cat_image(self, size: str = 'medium') -> dict:
        """Получает случайное изображение кошки"""
        try:
            response = self._make_request(Config.CAT_API_URL, timeout=10)
            data = response.json()[0]

            image_data = {
                'url': data['url'],
                'title': "Случайная кошка",
                'photographer': 'Cat API',
                'source': 'The Cat API',
                'image_id': data['id'],
                'width': data.get('width', 500),
                'height': data.get('height', 500),
                'size': size,
                'category': 'animals'
            }

            return {'success': True, 'data': image_data}

        except Exception as e:
            logger.error(f"Ошибка получения изображения кошки: {e}")
            return self.get_random_picsum_image(size)

    def search_unsplash_images(self, query: str, count: int = 10, size: str = 'medium') -> dict:
        """Поиск изображений через Unsplash"""
        try:
            if not Config.UNSPLASH_API_KEY:
                return {'success': False, 'error': 'Unsplash API ключ не установлен'}

            size_config = Config.IMAGE_SIZES.get(size, Config.IMAGE_SIZES['medium'])

            params = {
                'client_id': Config.UNSPLASH_API_KEY,
                'query': query,
                'per_page': min(count, 30),
                'w': size_config['width'],
                'h': size_config['height']
            }

            response = self._make_request(Config.UNSPLASH_SEARCH_URL, params=params, timeout=10)
            data = response.json()

            images = []
            for item in data.get('results', []):
                images.append({
                    'url': item['urls']['regular'],
                    'title': item.get('description', item.get('alt_description', 'Без названия')),
                    'photographer': item['user']['name'],
                    'photographer_url': item['user']['links']['html'],
                    'source': 'Unsplash',
                    'image_id': item['id'],
                    'width': item['width'],
                    'height': item['height'],
                    'size': size,
                    'category': 'search'
                })

            return {
                'success': True,
                'data': {
                    'images': images,
                    'query': query,
                    'source': 'Unsplash',
                    'total_found': len(images),
                    'search_id': hashlib.md5(f"{query}_{time.time()}".encode()).hexdigest()
                }
            }

        except Exception as e:
            logger.error(f"Ошибка поиска в Unsplash: {e}")
            return self.search_picsum_images(query, count, size)

    def search_picsum_images(self, query: str, count: int = 10, size: str = 'medium') -> dict:
        """Поиск изображений через Picsum"""
        try:
            size_config = Config.IMAGE_SIZES.get(size, Config.IMAGE_SIZES['medium'])

            # Получаем свежий список изображений
            all_images = self._get_picsum_image_list(1, 100)

            if not all_images:
                return self._get_fallback_images(query, count, size)

            # Перемешиваем для случайности
            random.shuffle(all_images)

            # Создаем уникальные изображения на основе запроса
            images = []
            used_ids = set()

            for img in all_images:
                if len(images) >= count:
                    break

                img_id = img['id']
                if img_id not in used_ids:
                    # Создаем уникальный URL с временной меткой
                    timestamp = int(time.time())
                    image_url = f"{Config.PICSUM_API_URL}/id/{img_id}/{size_config['width']}/{size_config['height']}?{timestamp}"

                    images.append({
                        'url': image_url,
                        'title': f"{img.get('author', 'Unknown')} - {query}",
                        'photographer': img.get('author', 'Неизвестный автор'),
                        'source': 'Picsum Photos',
                        'image_id': img_id,
                        'width': size_config['width'],
                        'height': size_config['height'],
                        'size': size,
                        'category': 'search'
                    })
                    used_ids.add(img_id)

            return {
                'success': True,
                'data': {
                    'images': images,
                    'query': query,
                    'source': 'Picsum Photos',
                    'total_found': len(images),
                    'search_id': hashlib.md5(f"{query}_{timestamp}".encode()).hexdigest()
                }
            }

        except Exception as e:
            logger.error(f"Ошибка поиска Picsum: {e}")
            return self._get_fallback_images(query, count, size)

    def _get_fallback_images(self, query: str, count: int, size: str = 'medium') -> dict:
        """Резервные изображения с гарантированной уникальностью"""
        size_config = Config.IMAGE_SIZES.get(size, Config.IMAGE_SIZES['medium'])
        images = []

        for i in range(count):
            # Создаем уникальные URL с разными размерами и временными метками
            timestamp = int(time.time()) + i
            image_url = f"https://picsum.photos/{size_config['width']}/{size_config['height']}?{timestamp}"

            images.append({
                'url': image_url,
                'title': f"Случайное изображение - {query}",
                'photographer': 'Picsum Photos',
                'source': 'Picsum Photos',
                'image_id': f"fallback_{timestamp}",
                'width': size_config['width'],
                'height': size_config['height'],
                'size': size,
                'category': 'search'
            })

        return {
            'success': True,
            'data': {
                'images': images,
                'query': query,
                'source': 'Picsum Photos',
                'total_found': len(images),
                'search_id': hashlib.md5(f"fallback_{query}_{time.time()}".encode()).hexdigest()
            }
        }

    @lru_cache(maxsize=100)
    def _get_picsum_image_list(self, page: int = 1, limit: int = 100) -> list:
        """Кэшированный метод получения списка изображений Picsum"""
        try:
            response = self._make_request(f"{Config.PICSUM_LIST_URL}?page={page}&limit={limit}")
            return response.json()
        except Exception as e:
            logger.error(f"Ошибка получения списка Picsum: {e}")
            return []

    def search_images(self, query: str, count: int = 10, size: str = 'medium') -> dict:
        """Основной метод поиска картинок"""
        if not query or len(query.strip()) < 2:
            return {'success': False, 'error': 'Слишком короткий запрос (минимум 2 символа)'}

        if len(query.strip()) > 100:
            return {'success': False, 'error': 'Слишком длинный запрос (максимум 100 символов)'}

        # Пробуем Unsplash, если есть ключ, иначе Picsum
        if Config.UNSPLASH_API_KEY:
            return self.search_unsplash_images(query.strip(), count, size)
        else:
            return self.search_picsum_images(query.strip(), count, size)

    def get_random_image_by_category(self, category: str, size: str = 'medium') -> dict:
        """Получает случайное изображение по категории"""
        if category == 'dogs':
            return self.get_dog_image(size)
        elif category == 'cats':
            return self.get_cat_image(size)
        elif category in Config.CATEGORIES:
            return self.get_unsplash_image(category, size)
        else:
            return self.get_random_picsum_image(size)

    def cleanup_old_sessions(self):
        """Очищает старые сессии поиска"""
        current_time = datetime.now()
        expired_sessions = []

        for user_id, session in self.user_search_sessions.items():
            session_time = datetime.fromisoformat(session['created_at'])
            if (current_time - session_time) > timedelta(hours=1):  # 1 час
                expired_sessions.append(user_id)

        for user_id in expired_sessions:
            del self.user_search_sessions[user_id]

        if expired_sessions:
            logger.info(f"🧹 Очищено {len(expired_sessions)} устаревших сессий поиска")


# ==================== РАСШИРЕННЫЙ СЕРВИС ПОГОДЫ ====================
class AdvancedWeatherService:
    """Улучшенный сервис для работы с погодой с кэшированием"""

    BASE_URL = "http://api.openweathermap.org/data/2.5/weather"

    def __init__(self):
        self.weather_cache = cachetools.TTLCache(maxsize=100, ttl=900)  # 15 минут
        self.session = requests.Session()

    @lru_cache(maxsize=50)
    def _get_cached_weather(self, city: str) -> dict:
        """Кэшированный метод получения погоды"""
        try:
            params = {
                'q': city,
                'appid': Config.WEATHER_API_KEY,
                'units': 'metric',
                'lang': 'ru'
            }

            response = self.session.get(self.BASE_URL, params=params, timeout=10)
            response.raise_for_status()
            return response.json()
        except Exception as e:
            logger.error(f"Ошибка получения погоды для {city}: {e}")
            raise

    @staticmethod
    def get_weather_icon(weather_code: str) -> str:
        icons = {
            '01d': '☀️', '01n': '🌙', '02d': '⛅', '02n': '☁️', '03d': '☁️', '03n': '☁️',
            '04d': '☁️', '04n': '☁️', '09d': '🌧️', '09n': '🌧️', '10d': '🌦️', '10n': '🌦️',
            '11d': '⛈️', '11n': '⛈️', '13d': '❄️', '13n': '❄️', '50d': '🌫️', '50n': '🌫️'
        }
        return icons.get(weather_code, '🌤️')

    @staticmethod
    def translate_description(description: str) -> str:
        translations = {
            'clear sky': 'ясно', 'few clouds': 'малооблачно', 'scattered clouds': 'рассеянные облака',
            'broken clouds': 'облачно с прояснениями', 'overcast clouds': 'пасмурно',
            'light rain': 'небольшой дождь', 'moderate rain': 'умеренный дождь',
            'heavy intensity rain': 'сильный дождь', 'very heavy rain': 'очень сильный дождь',
            'extreme rain': 'экстремальный дождь', 'freezing rain': 'ледяной дождь',
            'light snow': 'небольшой снег', 'snow': 'снег', 'heavy snow': 'сильный снег',
            'sleet': 'мокрый снег', 'shower rain': 'ливень', 'rain and snow': 'дождь со снегом',
            'thunderstorm': 'гроза', 'thunderstorm with light rain': 'гроза с небольшим дождем',
            'thunderstorm with rain': 'гроза с дождем', 'thunderstorm with heavy rain': 'гроза с сильным дождем',
            'mist': 'дымка', 'smoke': 'смог', 'haze': 'мгла', 'fog': 'туман'
        }
        return translations.get(description.lower(), description)

    def get_weather(self, city: str) -> dict:
        cache_key = hashlib.md5(city.lower().encode()).hexdigest()

        try:
            # Пробуем получить из кэша
            if cache_key in self.weather_cache:
                logger.debug(f"Используем кэшированную погоду для {city}")
                return self.weather_cache[cache_key]

            data = self._get_cached_weather(city)

            result = {
                'success': True,
                'data': {
                    'city': data['name'],
                    'country': data['sys']['country'],
                    'temperature': round(data['main']['temp']),
                    'feels_like': round(data['main']['feels_like']),
                    'description': data['weather'][0]['description'],
                    'icon': data['weather'][0]['icon'],
                    'humidity': data['main']['humidity'],
                    'pressure': data['main']['pressure'],
                    'wind_speed': data['wind']['speed'],
                    'visibility': data.get('visibility', 'N/A'),
                    'sunrise': datetime.fromtimestamp(data['sys']['sunrise']).strftime('%H:%M'),
                    'sunset': datetime.fromtimestamp(data['sys']['sunset']).strftime('%H:%M'),
                    'source': 'OpenWeatherMap'
                }
            }

            # Сохраняем в кэш
            self.weather_cache[cache_key] = result
            return result

        except requests.exceptions.HTTPError as e:
            if e.response.status_code == 404:
                return {'success': False, 'error': 'Город не найден. Проверьте название.'}
            elif e.response.status_code == 401:
                return {'success': False, 'error': 'Ошибка API ключа.'}
            else:
                return {'success': False, 'error': f'Ошибка API: {e.response.status_code}'}
        except requests.exceptions.Timeout:
            return {'success': False, 'error': 'Таймаут подключения.'}
        except requests.exceptions.ConnectionError:
            return {'success': False, 'error': 'Ошибка подключения к интернету.'}
        except Exception as e:
            logger.error(f"Ошибка получения погоды для {city}: {e}")
            return {'success': False, 'error': 'Неизвестная ошибка.'}


# ==================== ИНТЕРАКТИВНАЯ КЛАВИАТУРА ====================
class KeyboardManager:
    """Менеджер интерактивных клавиатур"""

    @staticmethod
    def create_city_keyboard():
        keyboard = []

        for row in Config.POPULAR_CITIES:
            keyboard_row = []
            for city in row:
                keyboard_row.append({
                    "text": f"🌆 {city}",
                    "callback_data": f"weather_{city}"
                })
            keyboard.append(keyboard_row)

        keyboard.append([
            {"text": "🏙️ Другой город", "callback_data": "weather_custom"},
            {"text": "🔄 Обновить", "callback_data": "weather_refresh"}
        ])

        return {"inline_keyboard": keyboard}

    @staticmethod
    def create_size_selection_keyboard():
        return {
            "inline_keyboard": [
                [
                    {"text": "📱 Маленькая", "callback_data": "size_small"},
                    {"text": "💻 Средняя", "callback_data": "size_medium"}
                ],
                [
                    {"text": "🖥️ Большая", "callback_data": "size_large"},
                    {"text": "🎯 Оригинал", "callback_data": "size_original"}
                ],
                [
                    {"text": "⬅️ Назад", "callback_data": "random_back"}
                ]
            ]
        }

    @staticmethod
    def create_category_selection_keyboard():
        return {
            "inline_keyboard": [
                [
                    {"text": "🌳 Природа", "callback_data": "category_nature"},
                    {"text": "🐶 Собаки", "callback_data": "category_dogs"}
                ],
                [
                    {"text": "🐱 Кошки", "callback_data": "category_cats"},
                    {"text": "📱 Техника", "callback_data": "category_technology"}
                ],
                [
                    {"text": "🍕 Еда", "callback_data": "category_food"},
                    {"text": "✈️ Путешествия", "callback_data": "category_travel"}
                ],
                [
                    {"text": "🎲 Случайная", "callback_data": "category_random"},
                    {"text": "📏 Размер", "callback_data": "random_size"}
                ],
                [
                    {"text": "⬅️ Назад", "callback_data": "random_back"}
                ]
            ]
        }

    @staticmethod
    def create_search_actions_keyboard(query: str, has_more: bool = True, size: str = 'medium'):
        keyboard = []

        if has_more:
            keyboard.append([{
                "text": "🔄 Другая картинка",
                "callback_data": f"search_more_{query}_{size}"
            }])

        keyboard.append([
            {"text": "🔍 Новый поиск", "callback_data": "search_new"},
            {"text": "📚 История поиска", "callback_data": "search_history"}
        ])

        keyboard.append([
            {"text": "🖼️ История просмотров", "callback_data": "viewed_history"},
            {"text": "🎲 Случайная картинка", "callback_data": "random_image"}
        ])

        return {"inline_keyboard": keyboard}

    @staticmethod
    def create_random_actions_keyboard(category: str = 'random', size: str = 'medium'):
        return {
            "inline_keyboard": [
                [
                    {"text": "🔄 Еще одна", "callback_data": f"random_another_{category}_{size}"},
                    {"text": "📏 Размер", "callback_data": "random_size"}
                ],
                [
                    {"text": "📚 Категории", "callback_data": "random_categories"},
                    {"text": "🖼️ История", "callback_data": "viewed_history"}
                ],
                [
                    {"text": "🔍 Поиск", "callback_data": "search_new"},
                    {"text": "📊 Статистика", "callback_data": "random_stats"}
                ]
            ]
        }

    @staticmethod
    def create_history_keyboard():
        return {
            "inline_keyboard": [
                [
                    {"text": "🔄 Обновить", "callback_data": "search_history"},
                    {"text": "🔍 Новый поиск", "callback_data": "search_new"}
                ],
                [
                    {"text": "🎲 Случайная", "callback_data": "random_image"},
                    {"text": "🖼️ Просмотры", "callback_data": "viewed_history"}
                ]
            ]
        }

    @staticmethod
    def create_viewed_history_keyboard():
        return {
            "inline_keyboard": [
                [
                    {"text": "🔄 Обновить", "callback_data": "viewed_history"},
                    {"text": "🗑️ Очистить", "callback_data": "clear_viewed"}
                ],
                [
                    {"text": "🎲 Случайная", "callback_data": "random_image"},
                    {"text": "🔍 Поиск", "callback_data": "search_new"}
                ]
            ]
        }

    @staticmethod
    def create_back_keyboard():
        return {
            "inline_keyboard": [[
                {"text": "⬅️ Назад", "callback_data": "search_back"}
            ]]
        }


# ==================== ОБРАБОТЧИКИ ====================
class CommandHandler:
    """Обработчик команд бота"""

    def __init__(self, base_url: str):
        self.base_url = base_url
        self.weather_service = AdvancedWeatherService()
        self.image_search_service = AdvancedImageSearchService()
        self.keyboard_manager = KeyboardManager()
        self.user_states = {}
        self.user_settings = {}  # Настройки пользователей (размер по умолчанию и т.д.)
        self.processed_messages = set()  # Множество обработанных сообщений (chat_id:message_id)
        self.last_cleanup_time = time.time()
        self.session = requests.Session()

    def cleanup_old_updates(self):
        """Очищает старые update_id для предотвращения утечки памяти"""
        current_time = time.time()
        if current_time - self.last_cleanup_time > 3600:  # Очистка каждый час
            # Удаляем старые записи старше 2 часов
            cutoff_time = current_time - 7200
            self.processed_messages = {msg_id for msg_id in self.processed_messages
                                       if int(msg_id.split(':')[1]) > cutoff_time}
            self.last_cleanup_time = current_time

    def is_message_processed(self, chat_id: int, message_id: int) -> bool:
        """Проверяет, было ли сообщение уже обработано"""
        message_key = f"{chat_id}:{message_id}"
        return message_key in self.processed_messages

    def mark_message_processed(self, chat_id: int, message_id: int):
        """Помечает сообщение как обработанное"""
        message_key = f"{chat_id}:{message_id}"
        self.processed_messages.add(message_key)

    def get_user_settings(self, user_id: int) -> dict:
        """Получает настройки пользователя"""
        if user_id not in self.user_settings:
            self.user_settings[user_id] = {
                'default_size': 'medium',
                'preferred_source': 'picsum',
                'last_category': 'random'
            }
        return self.user_settings[user_id]

    def is_awaiting_city(self, user_id: int) -> bool:
        """Проверяет, ожидает ли бот ввод города от пользователя"""
        state = self.user_states.get(user_id, {})
        return state.get('state') == 'awaiting_city'

    def is_awaiting_search_query(self, user_id: int) -> bool:
        """Проверяет, ожидает ли бот поисковый запрос"""
        state = self.user_states.get(user_id, {})
        return state.get('state') == 'awaiting_search_query'

    def handle_start(self, chat_id: int, user_id: int, user_name: str, message_id: int = None) -> str:
        """Обработка команды /start с защитой от дублирования"""
        logger.info(f"Команда /start от {user_name} (ID: {user_id})")

        # Проверяем, не обрабатывали ли мы уже это сообщение
        if message_id and self.is_message_processed(chat_id, message_id):
            logger.debug(f"⏩ Пропускаем уже обработанный /start: {chat_id}:{message_id}")
            return None

        response_text = f"""🎉 *Добро пожаловать, {user_name}!*

🤖 *YanaBot* с улучшенным поиском картинок 🔍

*Новые возможности:*
• 🎲 Случайные картинки по категориям
• 📏 Выбор размера (маленький, средний, большой)
• 🐶🐱 Отдельные API для животных
• 🖼️ История просмотренных картинок
• 🔍 Умный поиск по ключевым словам

*Основные команды:*
/start - Начать работу
/help - Помощь и справка  
/status - Статус системы
/weather - 🌤️ Узнать погоду
/search - 🔍 Поиск картинок
/random - 🎲 Случайная картинка
/history - 📚 История поиска
/viewed - 🖼️ Просмотренные картинки

*Каждая картинка уникальна!*"""

        # Помечаем сообщение как обработанное
        if message_id:
            self.mark_message_processed(chat_id, message_id)

        return response_text

    def handle_help(self, chat_id: int, user_id: int, user_name: str, message_id: int = None) -> str:
        """Обработка команды /help с защитой от дублирования"""
        if message_id and self.is_message_processed(chat_id, message_id):
            logger.debug(f"⏩ Пропускаем уже обработанный /help: {chat_id}:{message_id}")
            return None

        response_text = f"""🆘 *Помощь по боту*, {user_name}!

*Новые возможности поиска картинок:*
• 🎯 *Категории:* природа, животные, техника, еда, путешествия
• 📏 *Размеры:* маленькая (400x300), средняя (800x600), большая (1200x900)
• 🐕 *Специальные API:* собаки и кошки из отдельных источников
• 🖼️ *История просмотров:* все просмотренные картинки
• 🔍 *Умный поиск:* по ключевым словам через Unsplash

*Как использовать:*
1. /random - выбор категории и размера
2. /search - поиск по запросу
3. /viewed - история просмотренных картинок
4. Используйте кнопки для навигации"""

        if message_id:
            self.mark_message_processed(chat_id, message_id)

        return response_text

    def handle_status(self, chat_id: int, user_id: int, user_name: str, message_id: int = None) -> str:
        """Обработка команды /status с защитой от дублирования"""
        if message_id and self.is_message_processed(chat_id, message_id):
            logger.debug(f"⏩ Пропускаем уже обработанный /status: {chat_id}:{message_id}")
            return None

        role = "👑 Администратор" if security.is_admin(user_id) else "👤 Пользователь"
        access = "✅ Разрешен" if security.can_use_bot(user_id) else "❌ Запрещен"

        search_history_count = len(self.image_search_service.get_user_history(user_id))
        viewed_history_count = len(self.image_search_service.get_viewed_history(user_id))
        user_settings = self.get_user_settings(user_id)

        unsplash_status = "✅ Доступен" if Config.UNSPLASH_API_KEY else "❌ Не настроен"

        response_text = f"""📊 *Статус системы*

👤 *Пользователь:* {user_name}
🆔 *ID:* {user_id}
{role}
{access}

🤖 *Бот:* Активен ✅
🌤️ *Погода:* OpenWeatherMap
🖼️ *Unsplash:* {unsplash_status}
🐕 *Dog API:* ✅ Доступен
🐱 *Cat API:* ✅ Доступен

📊 *Ваша статистика:*
• 📚 Запросов поиска: {search_history_count}
• 🖼️ Просмотрено картинок: {viewed_history_count}
• 📏 Размер по умолчанию: {user_settings['default_size']}

🔄 *Кэш:* Автоочистка каждые 10 мин
📝 *Логи:* {Config.LOG_LEVEL}"""

        if message_id:
            self.mark_message_processed(chat_id, message_id)

        return response_text

    def handle_weather(self, chat_id: int, user_id: int, user_name: str, message_id: int = None):
        """Обработка команды /weather с защитой от дублирования"""
        if message_id and self.is_message_processed(chat_id, message_id):
            logger.debug(f"⏩ Пропускаем уже обработанный /weather: {chat_id}:{message_id}")
            return

        logger.info(f"Пользователь {user_name} запросил погоду")

        text = f"""🌤️ *Выберите город*

{user_name}, выберите город из списка или введите свой:

*Популярные города:*
• Москва, СПб, Сочи
• Екатеринбург, Новосибирск
• Казань, Краснодар, Владивосток

*Или нажмите* \"🏙️ Другой город\" *для ввода*"""

        keyboard = self.keyboard_manager.create_city_keyboard()

        if message_id:
            self.mark_message_processed(chat_id, message_id)
            success = self.edit_message_text(chat_id, message_id, text, keyboard)
            if not success:
                # Если редактирование не удалось, отправляем новое сообщение
                self.send_message(chat_id, text, keyboard)
        else:
            self.send_message(chat_id, text, keyboard)

    def handle_search(self, chat_id: int, user_id: int, user_name: str, message_id: int = None):
        """Обработка команды /search с защитой от дублирования"""
        if message_id and self.is_message_processed(chat_id, message_id):
            logger.debug(f"⏩ Пропускаем уже обработанный /search: {chat_id}:{message_id}")
            return

        logger.info(f"Пользователь {user_name} начал поиск")

        self.user_states[user_id] = {
            'state': 'awaiting_search_query',
            'message_id': message_id
        }

        text = f"""🔍 *Поиск картинок*

{user_name}, введите поисковый запрос:

*Примеры запросов:*
• кошки
• природа  
• технологии
• спорт
• еда

*Каждый раз новые уникальные картинки!*"""

        keyboard = self.keyboard_manager.create_back_keyboard()

        if message_id:
            self.mark_message_processed(chat_id, message_id)
            success = self.edit_message_text(chat_id, message_id, text, keyboard)
            if not success:
                self.send_message(chat_id, text, keyboard)
        else:
            self.send_message(chat_id, text, keyboard)

    def handle_search_query(self, chat_id: int, user_id: int, user_name: str, query: str, message_id: int = None):
        """Обработка поискового запроса с уникальными картинками"""
        if not query or len(query.strip()) < 2:
            self.send_message(chat_id, "❌ *Ошибка*\nЗапрос должен содержать минимум 2 символа.")
            return

        # Получаем сохраненный message_id
        state = self.user_states.get(user_id, {})
        original_message_id = state.get('message_id')

        if original_message_id:
            search_text = f"🔍 *Ищу уникальные картинки по запросу:* '{query.strip()}'"
            self.edit_message_text(chat_id, original_message_id, search_text, None)

        # Получаем настройки пользователя для размера
        user_settings = self.get_user_settings(user_id)
        size = user_settings['default_size']

        # Выполняем поиск с уникальными результатами
        search_result = self.image_search_service.search_images(query.strip(), count=15, size=size)

        if not search_result['success']:
            error_msg = search_result['error']
            logger.warning(f"Ошибка поиска для '{query}': {error_msg}")

            error_text = f"""❌ *Ошибка поиска*

*Запрос:* '{query.strip()}'
*Ошибка:* {error_msg}

Попробуйте другой запрос:"""

            keyboard = self.keyboard_manager.create_back_keyboard()

            if original_message_id:
                self.edit_message_text(chat_id, original_message_id, error_text, keyboard)
            else:
                self.send_message(chat_id, error_text, keyboard)
            return

        search_data = search_result['data']
        images = search_data['images']

        if not images:
            no_results_text = f"""❌ *Ничего не найдено*

*Запрос:* '{query.strip()}'
*Источник:* {search_data['source']}

Попробуйте изменить запрос:"""

            keyboard = self.keyboard_manager.create_back_keyboard()

            if original_message_id:
                self.edit_message_text(chat_id, original_message_id, no_results_text, keyboard)
            else:
                self.send_message(chat_id, no_results_text, keyboard)
            return

        # Сохраняем в историю
        self.image_search_service.add_to_history(user_id, query.strip(), len(images))

        # Сохраняем сессию поиска с ВСЕМИ изображениями
        self.image_search_service.save_search_session(user_id, query.strip(), images)

        # Получаем ПЕРВУЮ уникальную картинку
        first_image_result = self.image_search_service.get_next_unique_image(user_id)

        if not first_image_result['success']:
            self.send_message(chat_id, "❌ *Ошибка:* Не удалось получить картинку")
            return

        first_data = first_image_result['data']
        first_image = first_data['image']

        caption = self._create_image_caption(first_image, query.strip(), search_data['source'],
                                             first_data['current'], first_data['total'])

        keyboard = self.keyboard_manager.create_search_actions_keyboard(query.strip(),
                                                                        has_more=first_data['remaining'] > 0,
                                                                        size=size)

        success = self.send_photo(chat_id, first_image['url'], caption, keyboard)

        if success:
            logger.info(f"Успешно отправлена первая уникальная картинка для запроса '{query}'")

            success_text = f"""✅ *Найдено уникальных картинок:* {first_data['total']}

*Запрос:* '{query.strip()}'
*Источник:* {search_data['source']}
*Размер:* {size}

*Первая картинка отправлена выше ⬆️*
*Используйте кнопку \"🔄 Другая картинка\" для получения новых изображений*"""

            if original_message_id:
                self.edit_message_text(chat_id, original_message_id, success_text, None)
            else:
                self.send_message(chat_id, success_text)
        else:
            logger.error(f"Ошибка отправки картинки для запроса '{query}'")

        # Сбрасываем состояние
        self.user_states.pop(user_id, None)

    def handle_search_more(self, chat_id: int, user_id: int, user_name: str, query: str, size: str = 'medium'):
        """Обработка кнопки 'Другая картинка' - всегда новая картинка"""
        logger.info(f"Пользователь {user_name} запросил другую картинку для '{query}'")

        # Получаем следующую УНИКАЛЬНУЮ картинку
        more_result = self.image_search_service.get_next_unique_image(user_id)

        if not more_result['success']:
            error_msg = more_result['error']

            if "Больше нет" in error_msg:
                # Предлагаем новый поиск если картинки закончились
                self.send_message(chat_id,
                                  f"🎉 *Все картинки по запросу '{query}' показаны!*\n\n"
                                  f"*Найдено:* {len(self.image_search_service.user_search_sessions[user_id]['images'])} уникальных изображений\n"
                                  f"*Используйте* /search *для нового поиска*")
            else:
                self.send_message(chat_id, f"❌ *Ошибка:* {error_msg}")
            return

        more_data = more_result['data']
        image = more_data['image']

        caption = self._create_image_caption(image, query, "Picsum Photos",
                                             more_data['current'], more_data['total'])

        keyboard = self.keyboard_manager.create_search_actions_keyboard(query,
                                                                        has_more=more_data['remaining'] > 0,
                                                                        size=size)

        success = self.send_photo(chat_id, image['url'], caption, keyboard)

        if success:
            logger.info(f"Успешно отправлена новая уникальная картинка #{more_data['current']} для запроса '{query}'")
        else:
            logger.error(f"Ошибка отправки следующей картинки для запроса '{query}'")

    def handle_search_history(self, chat_id: int, user_id: int, user_name: str, message_id: int = None):
        """Обработка команды /history с защитой от дублирования"""
        if message_id and self.is_message_processed(chat_id, message_id):
            logger.debug(f"⏩ Пропускаем уже обработанный /history: {chat_id}:{message_id}")
            return

        history = self.image_search_service.get_user_history(user_id, limit=10)

        if not history:
            text = f"""📚 *История поиска*

{user_name}, у вас еще нет поисковых запросов.

Начните с команды /search или получите случайную картинку /random!"""
        else:
            text = f"""📚 *История поиска*

{user_name}, вот ваши последние {len(history)} запросов:

"""
            for i, item in enumerate(reversed(history), 1):
                time_str = datetime.fromisoformat(item['searched_at']).strftime("%d.%m %H:%M")
                text += f"{i}. *{item['query']}* - {item['results_count']} картинок ({time_str})\n"

            text += "\n*Каждый поиск возвращает уникальные картинки!*"

        keyboard = self.keyboard_manager.create_history_keyboard()

        if message_id:
            self.mark_message_processed(chat_id, message_id)
            success = self.edit_message_text(chat_id, message_id, text, keyboard)
            if not success:
                self.send_message(chat_id, text, keyboard)
        else:
            self.send_message(chat_id, text, keyboard)

    def handle_random_image(self, chat_id: int, user_id: int, user_name: str,
                            category: str = 'random', size: str = None, message_id: int = None):
        """Обработчик случайной картинки с категориями и размерами"""
        logger.info(f"Пользователь {user_name} запросил случайную картинку (категория: {category})")

        user_settings = self.get_user_settings(user_id)
        if size is None:
            size = user_settings['default_size']

        if message_id:
            loading_text = f"🎲 *Загружаю {category} картинку ({size})...*"
            self.edit_message_text(chat_id, message_id, loading_text, None)

        # Получаем случайную картинку по категории
        random_result = self.image_search_service.get_random_image_by_category(category, size)

        if random_result['success']:
            image_data = random_result['data']

            # Сохраняем в историю просмотров
            self.image_search_service.add_to_viewed_history(user_id, image_data)

            # Обновляем последнюю категорию
            user_settings['last_category'] = category

            caption = self._create_random_image_caption(image_data, category, size)

            keyboard = self.keyboard_manager.create_random_actions_keyboard(category, size)

            success = self.send_photo(chat_id, image_data['url'], caption, keyboard)

            if success:
                logger.info(f"Успешно отправлена {category} картинка для {user_name}")

                if message_id:
                    self.edit_message_text(chat_id, message_id,
                                           f"✅ *{category.capitalize()} картинка отправлена выше ⬆️*", None)
            else:
                logger.error("Ошибка отправки картинки")
                self.send_message(chat_id, "❌ *Ошибка загрузки картинки*")
        else:
            error_msg = random_result.get('error', 'Неизвестная ошибка')
            self.send_message(chat_id, f"❌ *Ошибка:* {error_msg}")

    def handle_random_categories(self, chat_id: int, user_id: int, user_name: str, message_id: int = None):
        """Показывает клавиатуру выбора категорий"""
        text = f"""🎲 *Выбор категории*

{user_name}, выберите категорию для случайной картинки:

*Доступные категории:*
• 🌳 Природа - пейзажи, природа
• 🐶 Собаки - случайные фото собак
• 🐱 Кошки - случайные фото кошек
• 📱 Техника - гаджеты, электроника
• 🍕 Еда - блюда, десерты
• ✈️ Путешествия - города, архитектура
• 🎲 Случайная - любая тематика

*Также можно выбрать размер картинки:*"""

        keyboard = self.keyboard_manager.create_category_selection_keyboard()

        if message_id:
            success = self.edit_message_text(chat_id, message_id, text, keyboard)
            if not success:
                self.send_message(chat_id, text, keyboard)
        else:
            self.send_message(chat_id, text, keyboard)

    def handle_random_size(self, chat_id: int, user_id: int, user_name: str, message_id: int = None):
        """Показывает клавиатуру выбора размера"""
        user_settings = self.get_user_settings(user_id)
        current_size = user_settings['default_size']

        text = f"""📏 *Выбор размера*

{user_name}, выберите размер картинок:

*Доступные размеры:*
• 📱 Маленькая - 400x300 (быстрая загрузка)
• 💻 Средняя - 800x600 (оптимальный вариант)
• 🖥️ Большая - 1200x900 (высокое качество)
• 🎯 Оригинал - исходный размер

*Текущий размер:* {current_size}

*Размер будет применяться для всех картинок:*"""

        keyboard = self.keyboard_manager.create_size_selection_keyboard()

        if message_id:
            success = self.edit_message_text(chat_id, message_id, text, keyboard)
            if not success:
                self.send_message(chat_id, text, keyboard)
        else:
            self.send_message(chat_id, text, keyboard)

    def handle_size_selection(self, chat_id: int, user_id: int, user_name: str, size: str, message_id: int):
        """Обрабатывает выбор размера"""
        user_settings = self.get_user_settings(user_id)
        user_settings['default_size'] = size

        size_names = {
            'small': 'маленькая',
            'medium': 'средняя',
            'large': 'большая',
            'original': 'оригинал'
        }

        text = f"""✅ *Размер изменен*

{user_name}, размер картинок установлен на *{size_names.get(size, size)}*.

*Теперь все картинки будут загружаться в выбранном размере.*

*Выберите категорию для случайной картинки:*"""

        keyboard = self.keyboard_manager.create_category_selection_keyboard()
        self.edit_message_text(chat_id, message_id, text, keyboard)

    def handle_viewed_history(self, chat_id: int, user_id: int, user_name: str, message_id: int = None):
        """Показывает историю просмотренных картинок"""
        viewed_history = self.image_search_service.get_viewed_history(user_id, limit=15)

        if not viewed_history:
            text = f"""🖼️ *История просмотренных картинок*

{user_name}, вы еще не просматривали картинки.

Начните с команды /random или /search!"""
        else:
            text = f"""🖼️ *История просмотренных картинок*

{user_name}, вот ваши последние {len(viewed_history)} просмотренных картинок:

"""
            for i, item in enumerate(reversed(viewed_history), 1):
                time_str = datetime.fromisoformat(item['viewed_at']).strftime("%d.%m %H:%M")
                category_emoji = self._get_category_emoji(item.get('category', 'random'))
                text += f"{i}. {category_emoji} *{item['title']}* - {item['source']} ({time_str})\n"

            text += f"\n*Всего просмотрено:* {len(self.image_search_service.get_viewed_history(user_id))} картинок"

        keyboard = self.keyboard_manager.create_viewed_history_keyboard()

        if message_id:
            success = self.edit_message_text(chat_id, message_id, text, keyboard)
            if not success:
                self.send_message(chat_id, text, keyboard)
        else:
            self.send_message(chat_id, text, keyboard)

    def handle_clear_viewed(self, chat_id: int, user_id: int, user_name: str, message_id: int):
        """Очищает историю просмотренных картинок"""
        if user_id in self.image_search_service.viewed_images:
            count = len(self.image_search_service.viewed_images[user_id])
            self.image_search_service.viewed_images[user_id] = []

            text = f"""🗑️ *История очищена*

{user_name}, история просмотренных картинок очищена.

*Удалено:* {count} картинок

*Начните просмотр новых картинок:*"""
        else:
            text = f"""ℹ️ *История пуста*

{user_name}, у вас нет просмотренных картинок.

*Начните просмотр новых картинок:*"""

        keyboard = self.keyboard_manager.create_category_selection_keyboard()
        self.edit_message_text(chat_id, message_id, text, keyboard)

    def handle_random_stats(self, chat_id: int, user_id: int, user_name: str, message_id: int):
        """Показывает статистику по картинкам"""
        viewed_history = self.image_search_service.get_viewed_history(user_id)
        search_history = self.image_search_service.get_user_history(user_id)

        # Статистика по категориям
        category_stats = {}
        for item in viewed_history:
            category = item.get('category', 'random')
            category_stats[category] = category_stats.get(category, 0) + 1

        # Статистика по источникам
        source_stats = {}
        for item in viewed_history:
            source = item.get('source', 'unknown')
            source_stats[source] = source_stats.get(source, 0) + 1

        text = f"""📊 *Статистика картинок*

👤 *Пользователь:* {user_name}

*Общая статистика:*
• 🖼️ Всего просмотрено: {len(viewed_history)} картинок
• 🔍 Выполнено поисков: {len(search_history)} запросов

*По категориям:*"""

        for category, count in category_stats.items():
            emoji = self._get_category_emoji(category)
            text += f"\n• {emoji} {category}: {count} картинок"

        text += "\n\n*По источникам:*"
        for source, count in source_stats.items():
            text += f"\n• {source}: {count} картинок"

        keyboard = self.keyboard_manager.create_random_actions_keyboard()
        self.edit_message_text(chat_id, message_id, text, keyboard)

    def handle_city_selection(self, chat_id: int, user_id: int, user_name: str, city: str, message_id: int):
        """Обработка выбора города из клавиатуры"""
        logger.info(f"Пользователь {user_name} выбрал город: {city}")

        # Показываем сообщение о загрузке
        loading_text = f"⏳ *Загружаю погоду для {city}...*"
        self.edit_message_text(chat_id, message_id, loading_text, None)

        # Получаем погоду
        weather_result = self.weather_service.get_weather(city)

        if not weather_result['success']:
            error_msg = weather_result['error']
            logger.warning(f"Ошибка получения погоды для {city}: {error_msg}")

            error_text = f"""❌ *Ошибка получения погоды*

*Город:* {city}
*Ошибка:* {error_msg}

Попробуйте выбрать другой город:"""

            keyboard = self.keyboard_manager.create_city_keyboard()
            self.edit_message_text(chat_id, message_id, error_text, keyboard)
            return

        weather_data = weather_result['data']
        icon = self.weather_service.get_weather_icon(weather_data['icon'])
        description = self.weather_service.translate_description(weather_data['description'])

        response_text = f"""{icon} *Погода в {weather_data['city']}, {weather_data['country']}*

🌡️ *Температура:* {weather_data['temperature']}°C
💭 *Ощущается как:* {weather_data['feels_like']}°C
📝 *Описание:* {description}
💧 *Влажность:* {weather_data['humidity']}%
🌬️ *Ветер:* {weather_data['wind_speed']} м/с
📊 *Давление:* {weather_data['pressure']} гПа

*Выберите другой город:*"""

        keyboard = self.keyboard_manager.create_city_keyboard()
        self.edit_message_text(chat_id, message_id, response_text, keyboard)

        logger.info(f"Успешно показана погода для {weather_data['city']}")

    def handle_custom_city(self, chat_id: int, user_id: int, user_name: str, message_id: int):
        """Обработка выбора 'Другой город'"""
        logger.info(f"Пользователь {user_name} выбрал ввод своего города")

        # Устанавливаем состояние ожидания города
        self.user_states[user_id] = {
            'state': 'awaiting_city',
            'message_id': message_id
        }

        text = f"""🏙️ *Ввод своего города*

{user_name}, введите название города:

*Примеры:*
• London
• New York
• Берлин
• Париж

*Или вернитесь к списку городов:*"""

        keyboard = self.keyboard_manager.create_back_keyboard()
        self.edit_message_text(chat_id, message_id, text, keyboard)

    def handle_custom_city_input(self, chat_id: int, user_id: int, user_name: str, city: str, message_id: int = None):
        """Обработка введенного пользователем города"""
        if not city or len(city.strip()) < 2:
            self.send_message(chat_id, "❌ *Ошибка*\nПожалуйста, введите корректное название города.")
            return

        # Получаем сохраненный message_id для редактирования
        state = self.user_states.get(user_id, {})
        original_message_id = state.get('message_id')

        if original_message_id:
            self.handle_city_selection(chat_id, user_id, user_name, city.strip(), original_message_id)
        else:
            # Если message_id не найден, отправляем новое сообщение
            self.handle_city_selection(chat_id, user_id, user_name, city.strip(), message_id)

        # Сбрасываем состояние
        self.user_states.pop(user_id, None)

    def _get_category_emoji(self, category: str) -> str:
        """Возвращает emoji для категории"""
        emojis = {
            'nature': '🌳',
            'dogs': '🐶',
            'cats': '🐱',
            'technology': '📱',
            'food': '🍕',
            'travel': '✈️',
            'random': '🎲',
            'search': '🔍',
            'animals': '🐾'
        }
        return emojis.get(category, '🖼️')

    def _create_random_image_caption(self, image_data: dict, category: str, size: str) -> str:
        """Создает подпись для случайной картинки"""
        category_emoji = self._get_category_emoji(category)
        size_names = {
            'small': 'маленький',
            'medium': 'средний',
            'large': 'большой',
            'original': 'оригинальный'
        }

        caption = f"""{category_emoji} *{category.capitalize()} картинка*

📝 *Название:* {image_data['title']}
👤 *Автор:* {image_data['photographer']}
🌐 *Источник:* {image_data['source']}
📏 *Размер:* {size_names.get(size, size)} ({image_data['width']}x{image_data['height']})

*Используйте кнопки для навигации:*"""

        return caption

    def _create_image_caption(self, image: dict, query: str, source: str, current: int, total: int) -> str:
        caption = f"""🔍 *Поиск:* '{query}'

📊 *Картинка:* {current} из {total}
📝 *Название:* {image.get('title', 'Без названия')}
🌐 *Источник:* {source}"""

        if image.get('photographer'):
            caption += f"\n👤 *Автор:* {image['photographer']}"

        caption += "\n\n*🔄 Каждая картинка уникальна!*"
        caption += "\n*Используйте кнопки ниже для навигации:*"
        return caption

    def send_message(self, chat_id: int, text: str, reply_markup: dict = None, parse_mode: str = "Markdown") -> bool:
        """Отправляет сообщение в чат"""
        try:
            data = {
                'chat_id': chat_id,
                'text': text,
                'parse_mode': parse_mode
            }

            if reply_markup:
                data['reply_markup'] = reply_markup

            logger.debug(f"Отправка сообщения в чат {chat_id}: {text[:100]}...")
            response = self.session.post(
                f"{self.base_url}/sendMessage",
                json=data,
                timeout=10
            )

            if response.status_code == 200:
                logger.debug(f"✅ Сообщение успешно отправлено в чат {chat_id}")
                return True
            else:
                logger.error(f"❌ Ошибка отправки сообщения: {response.status_code} - {response.text}")
                return False

        except Exception as e:
            logger.error(f"❌ Ошибка отправки сообщения: {e}")
            return False

    def send_photo(self, chat_id: int, photo_url: str, caption: str = "", reply_markup: dict = None,
                   parse_mode: str = "Markdown") -> bool:
        """Отправляет фото в чат"""
        try:
            data = {
                'chat_id': chat_id,
                'photo': photo_url,
                'caption': caption,
                'parse_mode': parse_mode
            }

            if reply_markup:
                data['reply_markup'] = reply_markup

            logger.debug(f"Отправка фото в чат {chat_id}: {photo_url}")
            response = self.session.post(
                f"{self.base_url}/sendPhoto",
                json=data,
                timeout=15
            )

            if response.status_code == 200:
                logger.debug(f"✅ Фото успешно отправлено в чат {chat_id}")
                return True
            else:
                logger.error(f"❌ Ошибка отправки фото: {response.status_code} - {response.text}")
                return False

        except Exception as e:
            logger.error(f"❌ Ошибка отправки фото: {e}")
            return False

    def edit_message_text(self, chat_id: int, message_id: int, text: str, reply_markup: dict = None,
                          parse_mode: str = "Markdown") -> bool:
        """Редактирует сообщение"""
        try:
            data = {
                'chat_id': chat_id,
                'message_id': message_id,
                'text': text,
                'parse_mode': parse_mode
            }

            if reply_markup:
                data['reply_markup'] = reply_markup

            logger.debug(f"Редактирование сообщения {message_id} в чате {chat_id}")
            response = self.session.post(
                f"{self.base_url}/editMessageText",
                json=data,
                timeout=10
            )

            if response.status_code == 200:
                logger.debug(f"✅ Сообщение {message_id} успешно отредактировано")
                return True
            else:
                logger.warning(f"⚠️ Не удалось отредактировать сообщение {message_id}: {response.status_code}")
                return False

        except Exception as e:
            logger.error(f"❌ Ошибка редактирования сообщения: {e}")
            return False


# ==================== ОСНОВНОЙ БОТ ====================
class ProductionBot:
    """Production-ready телеграм бот с улучшенными сервисами"""

    def __init__(self):
        try:
            Config.validate()
            self.base_url = f"https://api.telegram.org/bot{Config.BOT_TOKEN}"
            self.command_handler = CommandHandler(self.base_url)
            self.message_handler = MessageHandler(self.base_url)
            self.last_update_id = 0
            self.cleanup_interval = 3600  # Очистка каждые 1 час
            self.last_cleanup = time.time()
            self.processed_updates = set()  # Множество обработанных update_id
            self.session = requests.Session()  # Единая сессия для всех запросов
            self.is_running = False
            logger.info("✅ Конфигурация бота загружена успешно")
        except Exception as e:
            logger.error(f"❌ Ошибка инициализации бота: {e}")
            raise

    def periodic_cleanup(self):
        """Периодическая очистка устаревших данных"""
        current_time = time.time()
        if current_time - self.last_cleanup > self.cleanup_interval:
            self.command_handler.image_search_service.cleanup_old_sessions()
            self.command_handler.cleanup_old_updates()
            # Очищаем старые processed_updates для предотвращения утечки памяти
            cutoff_time = current_time - 3600
            self.processed_updates = {update_id for update_id in self.processed_updates
                                      if update_id > int(cutoff_time * 1000)}
            self.last_cleanup = current_time
            logger.info("✅ Выполнена периодическая очистка данных")

    def setup_bot_commands(self):
        commands = [
            {"command": "start", "description": "🚀 Начать работу с ботом"},
            {"command": "help", "description": "🆘 Получить справку"},
            {"command": "status", "description": "📊 Статус системы"},
            {"command": "weather", "description": "🌤️ Узнать погоду"},
            {"command": "search", "description": "🔍 Поиск картинок"},
            {"command": "random", "description": "🎲 Случайная картинка"},
            {"command": "history", "description": "📚 История поиска"},
            {"command": "viewed", "description": "🖼️ Просмотренные картинки"},
        ]

        try:
            response = self.session.post(
                f"{self.base_url}/setMyCommands",
                json={"commands": commands},
                timeout=10
            )

            if response.status_code == 200:
                logger.info("✅ Команды бота установлены")
            else:
                logger.warning(f"⚠️ Не удалось установить команды: {response.status_code}")

        except Exception as e:
            logger.error(f"❌ Ошибка установки команд: {e}")

    def get_bot_info(self):
        """Получает информацию о боте с улучшенной обработкой ошибок"""
        try:
            logger.info(f"🔍 Проверяем доступность бота по токену: {Config.BOT_TOKEN[:10]}...")

            response = self.session.get(
                f"{self.base_url}/getMe",
                timeout=10
            )

            logger.info(f"📡 Статус ответа: {response.status_code}")

            if response.status_code == 200:
                data = response.json()
                logger.info(f"📊 Ответ API: {data}")

                if data.get('ok'):
                    bot_info = data['result']
                    logger.info(f"✅ Бот найден: @{bot_info['username']} ({bot_info['first_name']})")
                    return data
                else:
                    logger.error(f"❌ Ошибка в ответе API: {data.get('description', 'Unknown error')}")
                    return None
            else:
                logger.error(f"❌ HTTP ошибка: {response.status_code} - {response.text}")
                return None

        except requests.exceptions.ConnectionError as e:
            logger.error(f"❌ Ошибка подключения к Telegram API: {e}")
            return None
        except requests.exceptions.Timeout as e:
            logger.error(f"❌ Таймаут подключения к Telegram API: {e}")
            return None
        except Exception as e:
            logger.error(f"❌ Неожиданная ошибка при получении информации о боте: {e}")
            return None

    def test_bot_connection(self):
        """Тестирует соединение с ботом"""
        logger.info("🔍 Тестируем соединение с Telegram API...")

        # Тест простого запроса
        try:
            response = self.session.get(
                f"{self.base_url}/getMe",
                timeout=10
            )

            if response.status_code == 401:
                logger.error("❌ Неверный токен бота")
                return False
            elif response.status_code == 200:
                data = response.json()
                if data.get('ok'):
                    logger.info("✅ Соединение с Telegram API установлено")
                    return True
                else:
                    logger.error(f"❌ Ошибка в ответе API: {data.get('description')}")
                    return False
            else:
                logger.error(f"❌ Неизвестная ошибка: {response.status_code}")
                return False

        except Exception as e:
            logger.error(f"❌ Ошибка соединения: {e}")
            return False

    def handle_409_error(self):
        """Обрабатывает ошибку 409 (Conflict) - другой экземпляр бота уже запущен"""
        logger.warning("⚠️ Обнаружена ошибка 409 - другой экземпляр бота уже запущен")

        try:
            # Пробуем получить информацию о текущих обновлениях
            response = self.session.get(
                f"{self.base_url}/getUpdates",
                timeout=10
            )

            if response.status_code == 200:
                data = response.json()
                if data.get('ok'):
                    # Сбрасываем webhook если он установлен
                    self.session.post(f"{self.base_url}/deleteWebhook", timeout=5)
                    logger.info("✅ Webhook сброшен, переключаемся на polling")

                    # Устанавливаем offset на последнее обновление + 1
                    updates = data.get('result', [])
                    if updates:
                        last_update_id = max(update['update_id'] for update in updates)
                        self.last_update_id = last_update_id + 1
                        logger.info(f"✅ Установлен offset: {self.last_update_id}")

                    return True

            return False

        except Exception as e:
            logger.error(f"❌ Ошибка при обработке конфликта: {e}")
            return False

    def run(self):
        logger.info("🚀 Запуск улучшенного бота с расширенными возможностями")
        self.is_running = True

        # Сначала тестируем соединение
        if not self.test_bot_connection():
            logger.error("❌ Не удалось установить соединение с Telegram API")
            print("❌ ОШИБКА: Проверьте токен бота в файле .env")
            print("ℹ️  Убедитесь, что:")
            print("   - Токен начинается с цифр и двоеточия")
            print("   - Токен получен от @BotFather")
            print("   - Файл .env находится в правильной директории")
            return

        # Затем получаем информацию о боте
        bot_info = self.get_bot_info()
        if bot_info and bot_info.get('ok'):
            bot_username = bot_info['result']['username']
            Config.BOT_USERNAME = bot_username
            logger.info(f"✅ Бот @{bot_username} доступен и готов к работе")
        else:
            logger.error("❌ Не удалось получить информацию о боте")
            print("❌ Критическая ошибка: бот недоступен")
            return

        self.setup_bot_commands()

        unsplash_status = "✅ Настроен" if Config.UNSPLASH_API_KEY else "❌ Не настроен"

        print(f"""
🤖 ADVANCED IMAGE BOT @{Config.BOT_USERNAME}
==================================================
✅ Конфигурация загружена
✅ Логирование: {Config.LOG_LEVEL}
✅ Погодный сервис: OpenWeatherMap
✅ Picsum Photos: ✅ Доступен
✅ Unsplash API: {unsplash_status}
✅ Dog API: ✅ Доступен
✅ Cat API: ✅ Доступен

🎯 НОВЫЕ ВОЗМОЖНОСТИ:
• 🎲 Категории: природа, животные, техника, еда, путешествия
• 📏 Размеры: маленький, средний, большой, оригинал
• 🐶🐱 Отдельные API для животных
• 🖼️ История просмотренных картинок
• 📊 Статистика по категориям

📍 /random - случайные картинки по категориям
🔍 /search - поиск по ключевым словам
🖼️ /viewed - история просмотренных картинок
⏹️  Ctrl+C для остановки
==================================================
        """)

        consecutive_errors = 0
        max_consecutive_errors = 5

        try:
            while self.is_running:
                try:
                    params = {
                        'timeout': Config.POLLING_TIMEOUT,
                        'offset': self.last_update_id + 1,
                        'allowed_updates': ['message', 'callback_query']
                    }

                    response = self.session.get(
                        f"{self.base_url}/getUpdates",
                        params=params,
                        timeout=Config.REQUEST_TIMEOUT + 10
                    )

                    if response.status_code == 200:
                        consecutive_errors = 0  # Сбрасываем счетчик ошибок
                        data = response.json()
                        if data.get('ok'):
                            updates = data.get('result', [])

                            if updates:
                                logger.debug(f"📨 Получено {len(updates)} обновлений")

                            for update in updates:
                                self.process_update(update)
                    elif response.status_code == 409:
                        # Ошибка конфликта - другой бот уже запущен
                        logger.warning("⚠️ Ошибка 409: Другой экземпляр бота уже запущен")
                        if self.handle_409_error():
                            logger.info("✅ Конфликт разрешен, продолжаем работу")
                        else:
                            logger.error("❌ Не удалось разрешить конфликт, пробуем продолжить")
                        consecutive_errors += 1
                    elif response.status_code == 401:
                        logger.error("❌ Неавторизован: неверный токен бота")
                        break
                    else:
                        logger.warning(f"⚠️ Ошибка получения обновлений: {response.status_code}")
                        consecutive_errors += 1

                    # Если слишком много ошибок подряд, делаем паузу
                    if consecutive_errors >= max_consecutive_errors:
                        logger.warning(f"⚠️ Слишком много ошибок подряд ({consecutive_errors}), пауза 30 секунд")
                        time.sleep(30)
                        consecutive_errors = 0

                    time.sleep(0.1)

                except KeyboardInterrupt:
                    logger.info("🛑 Бот остановлен пользователем")
                    self.is_running = False
                    break
                except requests.exceptions.Timeout:
                    logger.debug("⏰ Таймаут запроса getUpdates")
                    consecutive_errors += 1
                    continue
                except requests.exceptions.ConnectionError:
                    logger.warning("🌐 Ошибка подключения, пробуем переподключиться")
                    consecutive_errors += 1
                    time.sleep(5)
                    continue
                except Exception as e:
                    logger.error(f"⚠️ Ошибка в цикле: {e}")
                    consecutive_errors += 1
                    time.sleep(5)

        except Exception as e:
            logger.error(f"💥 Критическая ошибка: {e}")
        finally:
            self.is_running = False
            logger.info("🔚 Бот завершил работу")

    def process_update(self, update: dict):
        try:
            update_id = update['update_id']

            # Ключевое исправление: проверяем, не обрабатывали ли мы уже это обновление
            if update_id in self.processed_updates:
                logger.debug(f"⏩ Пропускаем уже обработанное обновление: {update_id}")
                return

            # Ключевое исправление: обновляем last_update_id ДО обработки
            if update_id <= self.last_update_id:
                return

            self.last_update_id = update_id
            self.processed_updates.add(update_id)

            # Выполняем периодическую очистку
            self.periodic_cleanup()

            if 'callback_query' in update:
                self._handle_callback_query(update['callback_query'])
                return

            message = update.get('message', {})
            chat_id = message.get('chat', {}).get('id')
            user_id = message.get('from', {}).get('id')
            user_name = message.get('chat', {}).get('first_name', 'Пользователь')
            text = message.get('text', '').strip()
            message_id = message.get('message_id')

            if not security.can_use_bot(user_id):
                self.message_handler.send_message(chat_id, "❌ *Доступ запрещен*")
                return

            # Проверяем, не обрабатывали ли мы уже это сообщение
            if message_id and self.command_handler.is_message_processed(chat_id, message_id):
                logger.debug(f"⏩ Пропускаем уже обработанное сообщение: {chat_id}:{message_id}")
                return

            if self.command_handler.is_awaiting_city(user_id):
                if text and not text.startswith('/'):
                    self.command_handler.handle_custom_city_input(chat_id, user_id, user_name, text, message_id)
                else:
                    self.command_handler.user_states.pop(user_id, None)
                    if text.startswith('/'):
                        self._handle_command(text, chat_id, user_id, user_name, message_id)

            elif self.command_handler.is_awaiting_search_query(user_id):
                if text and not text.startswith('/'):
                    self.command_handler.handle_search_query(chat_id, user_id, user_name, text, message_id)
                else:
                    self.command_handler.user_states.pop(user_id, None)
                    if text.startswith('/'):
                        self._handle_command(text, chat_id, user_id, user_name, message_id)

            elif text.startswith('/'):
                self._handle_command(text, chat_id, user_id, user_name, message_id)
            else:
                response = self.message_handler.handle_text(message)
                if response:
                    self.message_handler.send_message(chat_id, response)

        except Exception as e:
            logger.error(f"❌ Ошибка обработки обновления: {e}")

    def _handle_callback_query(self, callback_query: dict):
        try:
            # Сначала отвечаем на callback, чтобы убрать "часики"
            self.session.post(
                f"{self.base_url}/answerCallbackQuery",
                json={'callback_query_id': callback_query['id']},
                timeout=5
            )

            chat_id = callback_query['message']['chat']['id']
            user_id = callback_query['from']['id']
            user_name = callback_query['from'].get('first_name', 'Пользователь')
            message_id = callback_query['message']['message_id']
            callback_data = callback_query['data']

            if not security.can_use_bot(user_id):
                self.command_handler.edit_message_text(
                    chat_id, message_id,
                    "❌ *Доступ запрещен*",
                    None
                )
                return

            # Обработка категорий случайных картинок
            if callback_data.startswith('category_'):
                category = callback_data[9:]
                user_settings = self.command_handler.get_user_settings(user_id)
                size = user_settings['default_size']
                self.command_handler.handle_random_image(chat_id, user_id, user_name, category, size, message_id)

            # Обработка размеров
            elif callback_data.startswith('size_'):
                size = callback_data[5:]
                self.command_handler.handle_size_selection(chat_id, user_id, user_name, size, message_id)

            # Обработка случайных картинок
            elif callback_data.startswith('random_'):
                action = callback_data[7:]

                if action == 'categories':
                    self.command_handler.handle_random_categories(chat_id, user_id, user_name, message_id)
                elif action == 'size':
                    self.command_handler.handle_random_size(chat_id, user_id, user_name, message_id)
                elif action == 'back':
                    self.command_handler.handle_random_categories(chat_id, user_id, user_name, message_id)
                elif action == 'stats':
                    self.command_handler.handle_random_stats(chat_id, user_id, user_name, message_id)
                elif action.startswith('another_'):
                    parts = action[8:].split('_')
                    category = parts[0] if len(parts) > 0 else 'random'
                    size = parts[1] if len(parts) > 1 else None
                    self.command_handler.handle_random_image(chat_id, user_id, user_name, category, size, message_id)

            # Обработка истории просмотров
            elif callback_data == 'viewed_history':
                self.command_handler.handle_viewed_history(chat_id, user_id, user_name, message_id)
            elif callback_data == 'clear_viewed':
                self.command_handler.handle_clear_viewed(chat_id, user_id, user_name, message_id)

            # Обработка погоды
            elif callback_data.startswith('weather_'):
                city = callback_data[8:]
                if city == 'custom':
                    self.command_handler.handle_custom_city(chat_id, user_id, user_name, message_id)
                elif city == 'refresh':
                    self.command_handler.handle_weather(chat_id, user_id, user_name, message_id)
                elif city == 'back':
                    self.command_handler.handle_weather(chat_id, user_id, user_name, message_id)
                else:
                    self.command_handler.handle_city_selection(chat_id, user_id, user_name, city, message_id)

            # Обработка поиска
            elif callback_data.startswith('search_'):
                action = callback_data[7:]
                if action == 'history':
                    self.command_handler.handle_search_history(chat_id, user_id, user_name, message_id)
                elif action == 'new':
                    self.command_handler.handle_search(chat_id, user_id, user_name, message_id)
                elif action == 'back':
                    self.command_handler.handle_search(chat_id, user_id, user_name, message_id)
                elif action.startswith('more_'):
                    parts = action[5:].split('_')
                    query = parts[0]
                    size = parts[1] if len(parts) > 1 else 'medium'
                    self.command_handler.handle_search_more(chat_id, user_id, user_name, query, size)

            elif callback_data == 'random_image':
                self.command_handler.handle_random_categories(chat_id, user_id, user_name, message_id)

        except Exception as e:
            logger.error(f"❌ Ошибка обработки callback: {e}")

    def _handle_command(self, text: str, chat_id: int, user_id: int, user_name: str, message_id: int = None):
        command = text.split('@')[0]

        try:
            if command == '/start':
                response = self.command_handler.handle_start(chat_id, user_id, user_name, message_id)
                if response:  # Отправляем только если response не None
                    success = self.command_handler.send_message(chat_id, response)
                    if not success:
                        logger.error(f"❌ Не удалось отправить ответ на /start в чат {chat_id}")
            elif command == '/help':
                response = self.command_handler.handle_help(chat_id, user_id, user_name, message_id)
                if response:
                    success = self.command_handler.send_message(chat_id, response)
                    if not success:
                        logger.error(f"❌ Не удалось отправить ответ на /help в чат {chat_id}")
            elif command == '/status':
                response = self.command_handler.handle_status(chat_id, user_id, user_name, message_id)
                if response:
                    success = self.command_handler.send_message(chat_id, response)
                    if not success:
                        logger.error(f"❌ Не удалось отправить ответ на /status в чат {chat_id}")
            elif command == '/weather':
                self.command_handler.handle_weather(chat_id, user_id, user_name, message_id)
            elif command == '/search':
                self.command_handler.handle_search(chat_id, user_id, user_name, message_id)
            elif command == '/random':
                self.command_handler.handle_random_categories(chat_id, user_id, user_name, message_id)
            elif command == '/history':
                self.command_handler.handle_search_history(chat_id, user_id, user_name, message_id)
            elif command == '/viewed':
                self.command_handler.handle_viewed_history(chat_id, user_id, user_name, message_id)
            else:
                success = self.command_handler.send_message(chat_id, "❌ *Неизвестная команда*\nИспользуйте /help")
                if not success:
                    logger.error(f"❌ Не удалось отправить ответ на неизвестную команду в чат {chat_id}")

        except Exception as e:
            logger.error(f"❌ Ошибка команды {command}: {e}")
            self.command_handler.send_message(chat_id, "❌ *Ошибка обработки команды*")


# ==================== ОБРАБОТЧИК СООБЩЕНИЙ ====================
class MessageHandler:
    """Обработчик различных типов сообщений"""

    def __init__(self, base_url: str):
        self.base_url = base_url
        self.session = requests.Session()

    def handle_text(self, message: dict) -> str:
        text = message.get('text', '').strip()
        user_name = message.get('chat', {}).get('first_name', 'Пользователь')

        if not text:
            return "❌ Получено пустое сообщение"

        length = len(text)
        language = self._detect_language(text)

        return f"""👤 *{user_name}*, анализ сообщения:

💬 *Текст:* {text}
📊 *Длина:* {length} символов
🌍 *Язык:* {language}

*Основные команды:*
/random - 🎲 Случайные картинки
/search - 🔍 Поиск картинок
/viewed - 🖼️ Просмотренные
/weather - 🌤️ Погода
/help - 🆘 Помощь"""

    def _detect_language(self, text: str) -> str:
        ru_chars = set('абвгдеёжзийклмнопрстуфхцчшщъыьэюя')
        en_chars = set('abcdefghijklmnopqrstuvwxyz')

        ru_count = sum(1 for char in text.lower() if char in ru_chars)
        en_count = sum(1 for char in text.lower() if char in en_chars)

        if ru_count > en_count:
            return "русский"
        elif en_count > ru_count:
            return "английский"
        else:
            return "смешанный/неопределен"

    def send_message(self, chat_id: int, text: str, parse_mode: str = "Markdown") -> bool:
        try:
            response = self.session.post(
                f"{self.base_url}/sendMessage",
                json={
                    'chat_id': chat_id,
                    'text': text,
                    'parse_mode': parse_mode
                },
                timeout=10
            )
            return response.status_code == 200
        except Exception as e:
            logger.error(f"Ошибка отправки: {e}")
            return False


# ==================== ТОЧКА ВХОДА ====================
def main():
    """Точка входа"""
    try:
        print("🚀 Запуск телеграм бота...")

        # Проверяем, не запущен ли уже бот
        print("🔍 Проверка доступности бота...")

        bot = ProductionBot()
        bot.run()

    except KeyboardInterrupt:
        print("\n🛑 Бот остановлен пользователем")
    except Exception as e:
        logger.error(f"❌ Ошибка запуска: {e}")
        print(f"❌ Критическая ошибка: {e}")
        print("\n🔧 Рекомендации по устранению проблемы:")
        print("1. Проверьте токен бота в файле .env")
        print("2. Убедитесь, что токен получен от @BotFather")
        print("3. Проверьте подключение к интернету")
        print("4. Убедитесь, что бот активирован в Telegram")
        print("5. Убедитесь, что не запущено несколько экземпляров бота")


if __name__ == '__main__':
    main()