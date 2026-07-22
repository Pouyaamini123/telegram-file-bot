from aiogram.fsm.state import State, StatesGroup


class PdfStates(StatesGroup):
    collecting_photos = State()


class RenameStates(StatesGroup):
    waiting_file = State()
    waiting_new_name = State()


class CompressStates(StatesGroup):
    waiting_file = State()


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


class VideoToAudioStates(StatesGroup):
    waiting_video = State()


class VideoCompressStates(StatesGroup):
    waiting_video = State()


class TicketStates(StatesGroup):
    waiting_message = State()


class AdminStates(StatesGroup):
    waiting_channel = State()
    waiting_broadcast = State()
    waiting_ticket_reply = State()
