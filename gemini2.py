import logging
import json
import asyncio
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import Application, CommandHandler, MessageHandler, CallbackQueryHandler, ContextTypes, CallbackContext, filters
from telegram.error import TelegramError, BadRequest
import telegram
from telegram.constants import ChatType

# Telegram Bot Token
TELEGRAM_BOT_TOKEN = "8019224606:AAFjaLcfmFoBVUyiu5hgqu0rGgMCyVhjs-8"

# Admin ID
ADMIN_ID = 7355880912  # Kendi Telegram ID'nizi buraya yazın

# Veri dosyaları
DATA_FILE = "series.json"
USERS_FILE = "users.json"
SUBSCRIPTIONS_FILE = "subscriptions.json"

# Zorunlu abonelik kanalları (GÜNCELLENDİ)
REQUIRED_CHANNELS = {
    "-1001872012758": {
        "name": "Sinojektif",
        "url": "https://t.me/+38zLRfJhPac4ZGUy"
    },
    "-1001691057531": {
        "name": "Film Arama Grupumuz",
        "url": "https://t.me/+PLSKCdtcIL03ZGU6"
    }
}

# Geçici diziyi tutacak sözlük
last_series_per_admin = {}

# Reklam göndermeyi durdurmak için bayrak
stop_sending = False

# Logger ayarları
logging.basicConfig(format="%(asctime)s - %(name)s - %(levelname)s - %(message)s", level=logging.INFO)
logger = logging.getLogger(__name__)

# Global sözlük: chat_id -> silinecek mesaj ID'leri listesi
messages_to_delete = {}

# Uyarı Mesajı ve Silme Süresi
DELETION_WARNING_MESSAGE = (
    "📢 Dikkat! Bu videolar telif nedeniyle 60 saniye sonra otomatik silinir.\n"
    "🎬 Filmi ya da diziyi 24 saat içerisinde izle!:\n\n"
)
DELETION_DELAY_SECONDS = 60 # DEĞİŞTİRİLDİ: 1 dakika (60 saniye)

# Türkçe karakterleri düzelten fonksiyon
def normalize_text(text):
    replacements = {
        "ı": "i", "ç": "c", "ş": "s", "ö": "o", "ü": "u", "ğ": "g"
    }
    text = text.lower().strip()
    for turkish, ascii_ in replacements.items():
        text = text.replace(turkish, ascii_)
    return text.replace(" ", "_")

def is_banned(user_id):
    banned = load_data("banned.json")
    return str(user_id) in banned

def ban_user(user_id):
    banned = load_data("banned.json")
    banned[str(user_id)] = True
    save_data("banned.json", banned)

def load_data(file):
    try:
        with open(file, "r", encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}

def save_data(file, data):
    with open(file, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=4, ensure_ascii=False)

def load_subscriptions_data(file):
    try:
        with open(file, "r", encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}

def save_subscriptions_data(file, data):
    with open(file, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=4, ensure_ascii=False)

def save_user(user_id, username):
    users = load_data(USERS_FILE)
    if str(user_id) not in users:
        users[str(user_id)] = username
        save_data(USERS_FILE, users)

async def check_user_subscription_status(user_id: int, context: CallbackContext) -> bool:
    """Kullanıcının tüm zorunlu kanallara abone olup olmadığını kontrol eder."""
    for channel_id in REQUIRED_CHANNELS:
        try:
            chat_member = await context.bot.get_chat_member(chat_id=channel_id, user_id=user_id)
            if chat_member.status not in ["member", "administrator", "creator"]:
                return False
        except TelegramError as e:
            logger.error(f"Kanal üyelik kontrolünde hata oluştu {channel_id} için: {e}")
            return False
    return True

async def prompt_subscription(message: telegram.Message, deep_link_data: str = None) -> None:
    """Kullanıcıya abonelik mesajını ve butonlarını gönderir, grup/özel sohbet ayrımı yapar."""
    
    # Botun kullanıcı adını burada ayarlamanız gerekecek
    BOT_USERNAME = "@PopcornflixxBot" # BURAYI KENDİ BOTUNUZUN KULLANICI ADIYLA DOLDURUN!

    if message.chat.type == ChatType.PRIVATE:
        keyboard_buttons = []
        for channel_id, channel_info in REQUIRED_CHANNELS.items():
            keyboard_buttons.append([InlineKeyboardButton(channel_info["name"], url=channel_info["url"])])
        
        keyboard_buttons.append([InlineKeyboardButton("✅ Katıldım", callback_data="check_joined")])
        reply_markup = InlineKeyboardMarkup(keyboard_buttons)

        message_text = "Botu kullanmaya devam etmek için lütfen aşağıdaki tüm kanallara ve gruplara katılın ve ardından '✅ Katıldım' butonuna basın:"
        if deep_link_data:
            message_text += f"\n\n🚨 Bilgi: '/start {deep_link_data}' ile gelmiştiniz. Katılımınız onaylandıktan sonra bu isteğiniz otomatik olarak işlenecektir."
        
        await message.reply_text(message_text, reply_markup=reply_markup, parse_mode="HTML")
    else: # Eğer grup veya kanaldaysa
        await message.reply_text(
            f"🎬 Bu özelliği kullanmak için önce tüm kanallara abone olmanız gerekiyor.\n"
            f"Lütfen abone olmak için özel sohbette benimle başlayın: "
            f"[👉 Tıklayın](tg://user?id={message.bot.id}) veya @{BOT_USERNAME.replace('@','')}",
            parse_mode="Markdown"
        )


async def handle_subscription_check(update: Update, context: CallbackContext, deep_link_data: str = None) -> bool:
    """Abonelik kontrolü yapar ve gerekli durumlarda kullanıcıyı uyarır."""
    user = update.effective_user
    user_id = user.id

    if is_banned(user_id):
        await update.effective_message.reply_text("⛔ Bu botu kullanma izniniz yok.")
        return False

    save_user(user_id, user.username or user.first_name)

    subscriptions_data = load_subscriptions_data(SUBSCRIPTIONS_FILE)
    user_sub_info = subscriptions_data.get(str(user_id), {})

    is_subscribed = await check_user_subscription_status(user_id, context)

    user_sub_info["is_subscribed"] = is_subscribed
    if deep_link_data:
        user_sub_info["pending_deep_link"] = deep_link_data
    elif "pending_deep_link" not in user_sub_info:
        user_sub_info["pending_deep_link"] = None
    
    subscriptions_data[str(user_id)] = user_sub_info
    save_subscriptions_data(SUBSCRIPTIONS_FILE, subscriptions_data)

    if not is_subscribed:
        await prompt_subscription(update.effective_message, deep_link_data)
        return False
    else:
        return True

async def process_pending_deep_link(update: Update, context: CallbackContext):
    """Kullanıcının bekleyen derin linkini işler."""
    user_id = update.effective_user.id
    subscriptions_data = load_subscriptions_data(SUBSCRIPTIONS_FILE)
    user_sub_info = subscriptions_data.get(str(user_id), {})

    if user_sub_info.get("pending_deep_link"):
        series_name = user_sub_info["pending_deep_link"]
        user_sub_info["pending_deep_link"] = None # İşlendikten sonra derin linki temizle
        subscriptions_data[str(user_id)] = user_sub_info
        save_subscriptions_data(SUBSCRIPTIONS_FILE, subscriptions_data)
        
        if update.callback_query:
            await update.callback_query.message.delete()
        
        asyncio.create_task(send_episodes_task(update, context, series_name, is_deep_link=True)) 
        return True
    return False

async def start(update: Update, context: CallbackContext) -> None:
    user = update.message.from_user
    deep_link_data = None
    if context.args:
        deep_link_data = normalize_text("_".join(context.args))

    if await handle_subscription_check(update, context, deep_link_data):
        if not await process_pending_deep_link(update, context):
            if update.message.chat.type == ChatType.PRIVATE:
                await update.message.reply_text("🎬 Salam! Hansı serialı yada filmi axtarırsan? Adını yaz, sənə göndərəcəm!")

async def check_joined_callback(update: Update, context: CallbackContext) -> None: # 'Context' -> 'context' olarak değiştirildi
    query = update.callback_query
    await query.answer()
    user_id = query.from_user.id

    if await handle_subscription_check(update, context):
        if query.message:
            await query.edit_message_text("🎉 Başarıyla tüm kanallara katıldınız! Şimdi botu kullanmaya başlayabilirsiniz.")
        else:
            await context.bot.send_message(chat_id=user_id, text="🎉 Başarıyla tüm kanallara katıldınız! Şimdi botu kullanmaya başlayabilirsiniz.")
        await process_pending_deep_link(update, context)

async def ban(update: Update, context: CallbackContext) -> None:
    if update.message.from_user.id != ADMIN_ID:
        await update.message.reply_text("❌ Bu komutu sadece yönetici kullanabilir!")
        return

    if not context.args:
        await update.message.reply_text("⚠️ Kullanım: /ban <kullanıcı_id>")
        return

    user_id = context.args[0]
    ban_user(user_id)
    await update.message.reply_text(f"🚫 Kullanıcı yasaklandı: {user_id}")

async def add_series(update: Update, context: CallbackContext) -> None:
    if update.message.from_user.id != ADMIN_ID:
        await update.message.reply_text("❌ Bu komutu sadece yönetici kullanabilir!")
        return

    series_name = " ".join(context.args).strip()
    if not series_name:
        await update.message.reply_text("⚠️ Kullanım: /ekle <dizi adı>")
        return

    normalized_name = normalize_text(series_name)
    data = load_data(DATA_FILE)

    if normalized_name not in data:
        data[normalized_name] = []
        await update.message.reply_text(f"✅ '{series_name}' dizisi eklendi! Şimdi bölümleri video olarak gönderin.")
    else:
        await update.message.reply_text(f"ℹ️ '{series_name}' dizisi zaten var. Yeni bölümler ekleyebilirsin.")

    last_series_per_admin[update.message.from_user.id] = normalized_name
    save_data(DATA_FILE, data)

async def delete_series(update: Update, context: CallbackContext) -> None:
    if update.message.from_user.id != ADMIN_ID:
        await update.message.reply_text("❌ Bu komutu sadece yönetici kullanabilir!")
        return

    series_name = " ".join(context.args).strip()
    if not series_name:
        await update.message.reply_text("⚠️ Kullanım: /sil <dizi adı>")
        return

    normalized_name = normalize_text(series_name)
    data = load_data(DATA_FILE)

    if normalized_name in data:
        del data[normalized_name]
        save_data(DATA_FILE, data)
        await update.message.reply_text(f"✅ '{series_name}' dizisi silindi!")
    else:
        await update.message.reply_text("❌ Böyle bir dizi bulunamadı!")

async def save_episode(update: Update, context: CallbackContext) -> None:
    if update.message.from_user.id != ADMIN_ID:
        return

    if not update.message.video:
        return

    admin_id = update.message.from_user.id
    if admin_id not in last_series_per_admin:
        await update.message.reply_text("⚠️ Önce bir dizi seçin: /ekle <dizi adı>")
        return

    series_name = last_series_per_admin[admin_id]
    data = load_data(DATA_FILE)

    if series_name not in data:
        await update.message.reply_text("❌ Bu dizi artık mevcut değil. Yeniden /ekle ile seçmelisin.")
        return

    file_id = update.message.video.file_id
    caption = update.message.caption if update.message.caption else "Bölüm"

    data[series_name].append({"file_id": file_id, "caption": caption})
    save_data(DATA_FILE, data)
    await update.message.reply_text(f"✅ Bölüm kaydedildi: {caption} ({series_name})")

async def delete_messages_after_delay(chat_id: int, message_ids: list, delay: int, context: CallbackContext):
    await asyncio.sleep(delay)
    logger.info(f"Attempting to delete {len(message_ids)} messages for chat_id {chat_id} after {delay} seconds.")
    for message_id in message_ids:
        try:
            await context.bot.delete_message(chat_id=chat_id, message_id=message_id)
            logger.info(f"Deleted message {message_id} from chat {chat_id}.")
        except BadRequest as e:
            if "message to delete not found" in str(e).lower() or "message can't be deleted" in str(e).lower():
                logger.warning(f"Could not delete message {message_id} in chat {chat_id}: {e}")
            else:
                logger.error(f"Error deleting message {message_id} in chat {chat_id}: {e}")
        except Exception as e:
            logger.error(f"Unexpected error deleting message {message_id} in chat {chat_id}: {e}")
    
    if chat_id in messages_to_delete:
        del messages_to_delete[chat_id]

async def send_episodes_task(update: Update, context: CallbackContext, series_name: str, is_deep_link: bool = False) -> None:
    user = update.effective_user
    user_id = user.id
    chat_id = update.effective_chat.id

    subscriptions_data = load_subscriptions_data(SUBSCRIPTIONS_FILE)
    user_sub_info = subscriptions_data.get(str(user_id))

    if is_banned(user_id):
        await update.effective_message.reply_text("⛔ Bu botu kullanma izniniz yok.")
        return

    if not user_sub_info or not user_sub_info.get("is_subscribed"):
        await prompt_subscription(update.effective_message)
        return

    data = load_data(DATA_FILE)
    normalized_series_name = normalize_text(series_name)

    found_series = False
    messages_sent_for_deletion = [] # Bu liste silinecek mesajların ID'lerini tutacak

    for key in data.keys():
        if normalize_text(key) == normalized_series_name:
            found_series = True
            
            # Bölümler önce gönderilecek
            for episode in data[key]:
                try:
                    sent_message = await update.effective_message.reply_video(
                        video=episode["file_id"],
                        caption=episode["caption"],
                        protect_content=False
                    )
                    messages_sent_for_deletion.append(sent_message.message_id) # Video mesajı silinecekler listesine eklendi
                    logger.info(f"Sent episode message_id: {sent_message.message_id} to chat: {chat_id}") 
                    await asyncio.sleep(0.5)
                except TelegramError as e:
                    logger.error(f"Bölüm gönderilirken hata oluştu {user_id} için: {e}")
            
            # Bölümler gönderildikten sonra uyarı mesajını gönder
            warning_message = await update.effective_message.reply_text(DELETION_WARNING_MESSAGE)
            messages_sent_for_deletion.append(warning_message.message_id) # Uyarı mesajı silinecekler listesine eklendi
            logger.info(f"Sent warning message_id: {warning_message.message_id} to chat: {chat_id}") 

            # Yeniden İndirme Butonu mesajını gönder (Bu mesaj silinmeyecek)
            BOT_USERNAME = "@PopcornflixxBot" # BURAYI KENDİ BOTUNUZUN KULLANICI ADIYLA DOLDURUN!

            deep_link_url = f"https://t.me/{BOT_USERNAME}?start={normalized_series_name}"

            keyboard = [[InlineKeyboardButton("♻️ Yeniden İndirmek İçin Tıklayın", url=deep_link_url)]]
            reply_markup = InlineKeyboardMarkup(keyboard)
            
            restart_message = await update.effective_message.reply_text(
                "Bu filmi/diziyi yeniden indirmek için aşağıdaki butona tıklayın:",
                reply_markup=reply_markup
            )
            # restart_message.message_id BURADAN SİLME LİSTESİNE EKLENMİYOR
            logger.info(f"Sent restart button message_id: {restart_message.message_id} to chat: {chat_id}") 


            # Silme görevini zamanla
            if messages_sent_for_deletion:
                messages_to_delete[chat_id] = messages_sent_for_deletion
                logger.info(f"Scheduled deletion for {len(messages_sent_for_deletion)} messages in chat {chat_id}. Message IDs: {messages_sent_for_deletion}") 
                asyncio.create_task(delete_messages_after_delay(chat_id, messages_sent_for_deletion, DELETION_DELAY_SECONDS, context))
            
            return

    if not found_series:
        await update.effective_message.reply_text("❌ Bu dizi bulunamadı veya henüz bölüm eklenmedi!")

async def gonder_komut(update: Update, context: CallbackContext):
    asyncio.create_task(send_advert(update, context))

async def send_advert(update: Update, context: CallbackContext) -> None:
    global stop_sending

    if update.message.from_user.id != ADMIN_ID:
        await update.message.reply_text("❌ Bu komutu yalnız admin istifadə edə bilər.")
        return

    if not update.message.reply_to_message:
        await update.message.reply_text("⚠️ Zəhmət olmasa bir mesaja reply edib /gonder yazın.")
        return

    users = load_data(USERS_FILE)
    total = len(users)
    success = 0
    fail = 0

    msg = await update.message.reply_text(f"📤 Reklam göndərilir... (0/{total})")

    for idx, user_id in enumerate(users.keys(), 1):
        if stop_sending:
            await update.message.reply_text("🛑 Göndərmə dayandırıldı!")
            stop_sending = False
            return

        try:
            await context.bot.copy_message(
                chat_id=int(user_id),
                from_chat_id=update.message.chat_id,
                message_id=update.message.reply_to_message.message_id
            )
            success += 1
        except Exception:
            fail += 1

        await asyncio.sleep(0.05)

        if idx % 100 == 0 or idx == total:
            try:
                await msg.edit_text(f"📤 Göndərilir... ({idx}/{total}) ✅{success} ❌{fail}")
            except:
                pass

    await update.message.reply_text(f"✅ Bitdi! Uğurla göndərildi: {success}, Uğursuz: {fail}")

async def send_episodes(update: Update, context: CallbackContext) -> None:
    user_id = update.message.from_user.id
    subscriptions_data = load_subscriptions_data(SUBSCRIPTIONS_FILE)
    user_sub_info = subscriptions_data.get(str(user_id))

    if is_banned(user_id):
        await update.message.reply_text("⛔ Bu botu kullanma izniniz yok.")
        return

    if not user_sub_info or not user_sub_info.get("is_subscribed"):
        await prompt_subscription(update.message)
        return

    series_name = normalize_text(update.message.text.strip())
    asyncio.create_task(send_episodes_task(update, context, series_name, is_deep_link=False))

async def stop(update: Update, context: CallbackContext) -> None:
    global stop_sending
    if update.message.from_user.id == ADMIN_ID:
        stop_sending = True
        await update.message.reply_text("🛑 Göndərmə dayandırılacaq.")

async def check_statistics(update: Update, context: CallbackContext) -> None:
    if update.message.from_user.id == ADMIN_ID and update.message.text.lower() == "statistik":
        users = load_data(USERS_FILE)
        user_count = len(users)
        await update.message.reply_text(f"📊 Botu kullanan toplam kullanıcı sayısı: {user_count} kişi")

def main():
    app = Application.builder().token(TELEGRAM_BOT_TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("ekle", add_series))
    app.add_handler(CommandHandler("gonder", gonder_komut))
    app.add_handler(CommandHandler("stop", stop))
    app.add_handler(CommandHandler("sil", delete_series))
    app.add_handler(CommandHandler("ban", ban))
    app.add_handler(MessageHandler(filters.VIDEO, save_episode))
    
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND & filters.ChatType.PRIVATE, send_episodes))
    
    app.add_handler(MessageHandler(filters.TEXT, check_statistics))
    app.add_handler(CallbackQueryHandler(check_joined_callback, pattern="^check_joined$"))

    app.run_polling()

if __name__ == "__main__":
    main()