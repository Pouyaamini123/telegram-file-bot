from aiogram.fsm.state import State, StatesGroup


class PdfStates(StatesGroup):
    collecting_photos = State()


class RenameStates(StatesGroup):
    waiting_file = State()
    waiting_new_name = State()


class CompressStates(StatesGroup):
    collecting_files = State()


class UnzipStates(StatesGroup):
    waiting_zip = State()


class BuyStates(StatesGroup):
    waiting_amount = State()
    waiting_receipt = State()


class ImageConvertStates(StatesGroup):
    waiting_image = State()
    waiting_format = State()


class ImageResizeStates(StatesGroup):
    waiting_image = State()
    waiting_quality = State()


class WatermarkStates(StatesGroup):
    waiting_image = State()
    waiting_text = State()
    waiting_style = State()


class ImageStickerStates(StatesGroup):
    waiting_image = State()


class ImageEditStates(StatesGroup):
    waiting_image = State()
    waiting_effect = State()


class ImageDimStates(StatesGroup):
    waiting_image = State()
    waiting_dim = State()
    waiting_custom_dim = State()


class CollageStates(StatesGroup):
    collecting_photos = State()


class AudioToVoiceStates(StatesGroup):
    waiting_media = State()


class GiftRedeemStates(StatesGroup):
    waiting_code = State()


class VideoToAudioStates(StatesGroup):
    waiting_video = State()


class VideoCompressStates(StatesGroup):
    waiting_video = State()


class VideoMuteStates(StatesGroup):
    waiting_video = State()


class VideoNoteStates(StatesGroup):
    waiting_video = State()


class VideoToGifStates(StatesGroup):
    waiting_video = State()


class TicketStates(StatesGroup):
    waiting_message = State()


class AdminStates(StatesGroup):
    waiting_channel = State()
    waiting_broadcast = State()
    waiting_ticket_reply = State()
    waiting_gift_code = State()
