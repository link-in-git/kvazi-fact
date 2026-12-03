import requests
import time
import random
import os
import base64
import io
import textwrap
import json
from PIL import Image, ImageDraw, ImageFont

# ================= НАСТРОЙКИ (читаются из окружения) =================
TG_TOKEN = os.getenv("TG_TOKEN", "")
TG_CHANNEL = os.getenv("TG_CHANNEL", "")

VK_TOKEN = os.getenv("VK_TOKEN", "")          # user-токен (vk1.a...)
VK_GROUP_TOKEN = os.getenv("VK_GROUP_TOKEN", "")
VK_GROUP_ID = os.getenv("VK_GROUP_ID", "")
VK_API_VERSION = "5.199"

# Cloudflare (генерация картинок)
CF_ACCOUNT_ID = os.getenv("CF_ACCOUNT_ID", "")
CF_API_TOKEN = os.getenv("CF_API_TOKEN", "")

# Gemini (генерация текста)
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
GEMINI_PROXY = os.getenv("GEMINI_PROXY", "")   # На GitHub Actions оставить ""
GEMINI_MODELS = [
    "gemini-flash-latest", "gemini-flash-lite-latest",
    "gemini-2.5-flash", "gemini-2.5-flash-lite", "gemini-2.0-flash",
]

INTERVAL_SECONDS = int(os.getenv("INTERVAL_SECONDS", "14400"))  # 4 часа
MIN_TEXT_LEN = 750

# Темы для фактов
TOPICS = [
    "Физика", "Химия", "Биология", "Астрономия", "Космонавтика",
    "Медицина", "Генетика", "Психология", "Нейробиология", "Археология",
    "История", "Антропология", "Социология", "Экономика", "Политология",
    "Лингвистика", "Философия", "Искусство", "Музыка", "Литература",
    "Архитектура", "Технологии", "Информатика", "Искусственный интеллект", "Робототехника",
    "Инженерия", "Транспорт", "Строительство", "География", "Геология",
    "Экология", "Зоология", "Ботаника", "Океанология", "Энтомология",
    "Микробиология", "Криминалистика", "Военная история", "Спорт", "Питание и кулинария",
    "Мода и дизайн", "Кино", "Глобальные катастрофы", "Загадки природы",
]
TOPICS_ORIGINAL = TOPICS.copy()
random.shuffle(TOPICS)
# =========================================================================


# =====================================================
# 1. GEMINI: ТЕКСТ (авто-перебор моделей)
# =====================================================
def _gemini_session():
    sess = requests.Session()
    sess.headers.update({"x-goog-api-key": GEMINI_API_KEY})
    if GEMINI_PROXY:
        sess.proxies = {"http": GEMINI_PROXY, "https": GEMINI_PROXY}
    return sess

def _gemini_call(model, prompt, sess):
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    return sess.post(url, json={
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.85, "maxOutputTokens": 2048},
    }, timeout=(15, 240))

def ask_llm(prompt):
    sess = _gemini_session()
    for model in GEMINI_MODELS:
        for attempt in range(1, 3):
            try:
                r = _gemini_call(model, prompt, sess)
            except requests.exceptions.Timeout:
                print(f"    ⚠️ {model}: таймаут, беру след. модель...")
                break
            if r.status_code == 404:
                print(f"    ⚠️ {model}: нет такой модели, пропускаю...")
                break
            if r.status_code in (429, 503):
                print(f"    ⚠️ {model}: {r.status_code} (перегруз), жду 25с...")
                time.sleep(25)
                continue
            if r.status_code != 200:
                print(f"    ❌ {model} HTTP {r.status_code}: {r.text[:200]}")
                break
            
            data = r.json()
            cands = data.get("candidates") or []
            if not cands:
                break
            parts = cands[0].get("content", {}).get("parts", [])
            text = "".join(p.get("text", "") for p in parts).strip()
            if text:
                return text
            break
    raise RuntimeError("Ни одна модель Gemini не ответила")


# =====================================================
# 2. ГЕНЕРАЦИЯ ТЕКСТА (Факты)
# =====================================================
def generate_content():
    global TOPICS
    if not TOPICS:
        print("🔄 Темы закончились, начинаем новый круг...")
        TOPICS = TOPICS_ORIGINAL.copy()
        random.shuffle(TOPICS)

    topic = TOPICS.pop()

    prompt = (
        f"Ты — главный редактор научно-популярного канала. Тема номера: {topic}.\n\n"
        "ЗАДАНИЕ:\n"
        "1. Сам выбери конкретный, узкий и удивительный подраздел внутри этой темы.\n"
        "2. Придумай один абсолютно выдуманный, но очень правдоподобный и увлекательный факт.\n"
        f"3. ОБЪЁМ: СТРОГО от {MIN_TEXT_LEN} до 1000 символов с пробелами.\n"
        "4. СТРУКТУРА: обязательно раздели текст на 2-3 коротких абзаца (каждый абзац отделяй пустой строкой \\n\\n).\n"
        "5. НАЧАЛО ПОСТА: цепляющее (вопрос, сенсация, парадокс).\n"
        "6. СТИЛЬ: псевдонаучный. Сошлись на выдуманное исследование, назови выдуманный университет и конкретные цифры.\n"
        "7. Придумай короткий ЗАГОЛОВОК (до 40 символов) для наложения на картинку.\n"
        "8. Напиши промпт на АНГЛИЙСКОМ языке для нейросети-художника. Опиши только визуальную сцену.\n\n"
        "Формат ответа строго такой (без лишних вступлений, без markdown):\n"
        "ЗАГОЛОВОК: [твой заголовок]\n"
        "ТЕКСТ: [твой факт на русском, с абзацами]\n"
        "ПРОМПТ: [описание картинки на английском]"
    )

    print(f"\n[{time.strftime('%H:%M:%S')}] Тема: {topic}. Gemini думает...")

    for attempt in range(1, 4):
        try:
            response = ask_llm(prompt).strip()

            h_start = response.find("ЗАГОЛОВОК:")
            t_start = response.find("ТЕКСТ:")
            p_start = response.find("ПРОМПТ:")

            headline, fact_text, image_prompt = "", "", ""
            if h_start != -1 and t_start != -1:
                headline = response[h_start + len("ЗАГОЛОВОК:"):t_start].strip()
            if t_start != -1 and p_start != -1:
                fact_text = response[t_start + len("ТЕКСТ:"):p_start].strip()
            elif t_start != -1:
                fact_text = response[t_start + len("ТЕКСТ:"):].strip()
            if p_start != -1:
                image_prompt = response[p_start + len("ПРОМПТ:"):].strip()

            if not fact_text:
                fact_text = response

            headline = headline.replace("**", "").replace("*", "").replace("`", "").strip()
            fact_text = fact_text.replace("**", "").replace("*", "").replace("`", "").strip()
            image_prompt = image_prompt.replace("**", "").replace("*", "").replace("`", "").strip()

            if not image_prompt:
                print(f"    ⚠️ Попытка {attempt}: модель не дописала ПРОМПТ, повторяю...")
                continue

            if len(fact_text) < MIN_TEXT_LEN:
                print(f"    ⚠️ Попытка {attempt}: текст слишком короткий ({len(fact_text)} симв.), повторяю...")
                continue

            # FALLBACK АБЗАЦЕВ
            if '\n\n' not in fact_text and len(fact_text) > 400:
                sentences = [s.strip() for s in fact_text.replace('\n', ' ').split('. ') if s.strip()]
                if len(sentences) >= 6:
                    third = len(sentences) // 3
                    p1 = '. '.join(sentences[:third]) + '.'
                    p2 = '. '.join(sentences[third:2*third]) + '.'
                    p3 = '. '.join(sentences[2*third:])
                    if not p3.endswith('.'): p3 += '.'
                    fact_text = p1 + '\n\n' + p2 + '\n\n' + p3
                    print(f"    ℹ️ Абзацы расставлены автоматически")

            if len(fact_text) > 1024:
                fact_text = fact_text[:1021] + "..."

            print(f"✅ Факт готов ({len(fact_text)} симв., абзацев: {fact_text.count(chr(10)+chr(10))+1})")
            print(f"✅ Заголовок: {headline}")
            return headline, fact_text, image_prompt

        except Exception as e:
            print(f"❌ Ошибка ИИ (попытка {attempt}): {e}")
            time.sleep(3 * attempt)

    print("❌ Не удалось получить текст нужной длины за 3 попытки")
    return "", "", ""


# =====================================================
# 3. ГЕНЕРАЦИЯ КАРТИНКИ (Cloudflare) + НОРМАЛИЗАЦИЯ
# =====================================================
def generate_image(prompt):
    if not prompt:
        return None

    # Улучшенный промпт для научных/атмосферных фонов
    final_prompt = (f"{prompt}, highly detailed, scientific illustration or photorealistic macro photography, "
                    f"educational aesthetic, cinematic lighting, 8k resolution, "
                    f"ABSOLUTELY NO TEXT, NO LETTERS, NO WORDS, NO SIGNS, NO WATERMARK")

    url = (f"https://api.cloudflare.com/client/v4/accounts/{CF_ACCOUNT_ID}"
           f"/ai/run/@cf/black-forest-labs/flux-1-schnell")
    sess = requests.Session()
    sess.headers.update({"Authorization": f"Bearer {CF_API_TOKEN}"})
    sess.proxies = {}

    for attempt in range(1, 4):
        print(f"[-] Генерация картинки (попытка {attempt}/3)...")
        try:
            r = sess.post(url, json={"prompt": final_prompt}, timeout=(10, 120))
            if r.status_code != 200:
                print(f"⚠️ Cloudflare HTTP {r.status_code}: {r.text[:150]}")
                time.sleep(2 * attempt)
                continue

            ct = r.headers.get("Content-Type", "")
            img_bytes = None
            if "json" in ct:
                data = r.json()
                result = data.get("result", {})
                img_b64 = result.get("image") if isinstance(result, dict) else result
                if img_b64:
                    img_bytes = base64.b64decode(img_b64)
            elif "image" in ct:
                img_bytes = r.content

            if not img_bytes:
                time.sleep(2 * attempt)
                continue

            img = Image.open(io.BytesIO(img_bytes)).convert("RGB")
            img.save("temp_image.jpg", format="JPEG", quality=92, optimize=False, progressive=False)
            print(f"✅ Картинка нормализована в JPEG ({os.path.getsize('temp_image.jpg')} байт)")
            return "temp_image.jpg"

        except Exception as e:
            print(f"⚠️ Ошибка Cloudflare: {e}")
            time.sleep(3 * attempt)
    return None


# =====================================================
# 4. НАЛОЖЕНИЕ ТЕКСТА НА КАРТИНКУ (Pillow)
# =====================================================
def add_text_to_image(image_path, headline):
    if not headline or not os.path.exists(image_path):
        return image_path

    try:
        img = Image.open(image_path).convert("RGBA")
        overlay = Image.new('RGBA', img.size, (255, 255, 255, 0))
        draw = ImageDraw.Draw(overlay)

        font = None
        for font_path in [
            "C:\\Windows\\Fonts\\arialbd.ttf",
            "C:\\Windows\\Fonts\\arial.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"
        ]:
            try:
                font = ImageFont.truetype(font_path, 48)
                break
            except Exception:
                continue
        if font is None:
            font = ImageFont.load_default()

        lines = textwrap.wrap(headline, width=22) or [headline]
        line_height = 58
        padding = 28
        box_height = len(lines) * line_height + padding * 2

        draw.rectangle([(0, img.height - box_height), (img.width, img.height)], fill=(0, 0, 0, 170))
        img = Image.alpha_composite(img, overlay)
        draw_text = ImageDraw.Draw(img)
        y_offset = img.height - box_height + padding
        for line in lines:
            bbox = draw_text.textbbox((0, 0), line, font=font)
            text_w = bbox[2] - bbox[0]
            x = (img.width - text_w) / 2
            draw_text.text((x, y_offset), line, font=font, fill="white")
            y_offset += line_height

        img = img.convert("RGB")
        img.save(image_path, format="JPEG", quality=95)
        print(f"✅ Текст '{headline}' наложен на картинку!")
        return image_path
    except Exception as e:
        print(f"⚠️ Ошибка наложения текста (отправляем как есть): {e}")
        return image_path


# =====================================================
# 5. ВК: ПУБЛИКАЦИЯ
# =====================================================
def vk_request(method, token, **params):
    params.update({"access_token": token, "v": VK_API_VERSION})
    r = requests.post(f"https://api.vk.com/method/{method}", data=params, timeout=60)
    return r.json()

def vk_upload_photo(image_path, gid):
    last_err = None
    for try_num in range(1, 4):
        try:
            up = vk_request("photos.getWallUploadServer", VK_TOKEN, group_id=gid)
            if "error" in up:
                raise RuntimeError(f"getWallUploadServer: {up['error']}")
            upload_url = up["response"]["upload_url"]

            sess = requests.Session()
            sess.proxies = {}
            with open(image_path, "rb") as f:
                r = sess.post(upload_url, files={"file1": ("upload.jpg", f, "image/jpeg")}, timeout=120)

            try:
                up_data = r.json()
            except Exception:
                snippet = (r.text[:300] if r.text else "<пустое тело>")
                raise RuntimeError(f"upload-сервер вернул НЕ JSON (status={r.status_code}): {snippet!r}")

            if "error" in up_data:
                raise RuntimeError(f"upload: {up_data['error']}")
            if not up_data.get("photo"):
                raise RuntimeError(f"upload вернул пустой photo: {up_data}")

            save = vk_request("photos.saveWallPhoto", VK_TOKEN, group_id=gid, **up_data)
            if "error" in save:
                raise RuntimeError(f"saveWallPhoto: {save['error']}")

            photo = save["response"][0]
            print(f"    [debug] upload ok на попытке {try_num}")
            return f"photo{photo['owner_id']}_{photo['id']}"

        except Exception as e:
            last_err = e
            print(f"    ⚠️ Попытка загрузки {try_num}/3 не удалась: {e}")
            time.sleep(2 * try_num)

    raise RuntimeError(f"Не удалось загрузить фото за 3 попытки. Последняя ошибка: {last_err}")

def post_to_vk(text, image_path=None):
    print("\n[-] Публикуем в ВКонтакте...")
    if not VK_GROUP_TOKEN or not VK_GROUP_ID:
        print("⚠️ VK_GROUP_TOKEN или VK_GROUP_ID не заданы. Пропускаю ВК.")
        return

    gid = str(VK_GROUP_ID).lstrip("-")
    owner_id = -int(gid)

    attachments = None
    if image_path and os.path.exists(image_path):
        print("    [1/2] Загружаю фото...")
        try:
            attachments = vk_upload_photo(image_path, gid)
            print(f"    ✅ Фото загружено: {attachments}")
        except Exception as e:
            print(f"    ⚠️ Не удалось загрузить фото: {e}")

    print("    [2/2] Публикую пост на стену...")
    params = {"owner_id": owner_id, "message": text, "from_group": 1}
    if attachments:
        params["attachments"] = attachments

    post = vk_request("wall.post", VK_GROUP_TOKEN, **params)
    if "error" in post:
        print(f"    ❌ Ошибка wall.post: {post['error']}")
    else:
        print(f"    ✅ УСПЕХ! Пост в ВК опубликован. ID: {post['response']['post_id']}")


# =====================================================
# 6. TELEGRAM: ПУБЛИКАЦИЯ
# =====================================================
def post_to_telegram(text, image_path=None):
    if not TG_TOKEN or not TG_CHANNEL:
        return
    print("\n[-] Публикуем в Telegram...")
    if image_path and os.path.exists(image_path):
        try:
            with open(image_path, "rb") as photo:
                files = {'photo': ('image.jpg', photo, 'image/jpeg')}
                r = requests.post(f"https://api.telegram.org/bot{TG_TOKEN}/sendPhoto",
                                  data={"chat_id": TG_CHANNEL, "caption": text[:1024]},
                                  files=files, timeout=60)
            print("✅ Telegram: фото+текст" if r.status_code == 200 else f"❌ ТГ: {r.text}")
        except Exception as e:
            print(f"⚠️ Ошибка ТГ: {e}")
    else:
        try:
            r = requests.post(f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage",
                              json={"chat_id": TG_CHANNEL, "text": text[:1024]}, timeout=60)
            print("✅ Telegram: текст" if r.status_code == 200 else f"❌ ТГ: {r.text}")
        except Exception as e:
            print(f"⚠️ Ошибка ТГ: {e}")


# =====================================================
# 7. ОДИН ПРОГОН + ТОЧКА ВХОДА
# =====================================================
def run_once():
    try:
        headline, fact, img_prompt = generate_content()
        headline = (headline or "").replace("*", "").strip()
        fact = (fact or "").replace("*", "").strip()
        if fact and img_prompt:
            image_path = generate_image(img_prompt)
            if image_path and headline:
                image_path = add_text_to_image(image_path, headline)
            
            post_to_vk(fact, image_path)
            post_to_telegram(fact, image_path)

            if image_path and os.path.exists(image_path):
                os.remove(image_path)
                print("🗑️ Временный файл удалён")
    except Exception as e:
        print(f"💥 Критическая ошибка: {e}")
        import traceback; traceback.print_exc()

if __name__ == "__main__":
    if os.getenv("RUN_ONCE") == "1":
        run_once()  # Режим GitHub Actions
    else:
        print("🚀 Локальный режим (цикл).")
        while True:
            run_once()
            print(f"\n💤 Ждём {INTERVAL_SECONDS // 3600} ч...\n")
            time.sleep(INTERVAL_SECONDS)
