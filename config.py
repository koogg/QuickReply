APP_NAME = '快捷回复'
APP_VERSION = '1.1.1'
APP_AUTHOR = 'KOOGG'
APP_WINDOW_TITLE = f'{APP_NAME} v{APP_VERSION}'

DATA_FILE = 'Date.json'
BACKUP_DIR = 'backup'
TRASH_DIR = 'media_trash'             # 清理文件时转移到此目录，便于撤销
TRAY_ICON_PATH = 'icon.ico'
MEDIA_BASE_DIR = 'media_files'
MEDIA_IMAGES_SUBDIR = 'images'
MEDIA_FILES_SUBDIR = 'files'
MENU_PREVIEW_LENGTH = 45
LIST_PREVIEW_LENGTH = 45
EDITOR_IMAGE_MAX_WIDTH = 50           # 编辑器内 img 显示宽度（仅用于显示，不写入保存内容）
PASTE_TEXT_DELAY_MS = 80              # 分段文本粘贴后处理下一项的间隔(ms)
PASTE_FILE_DELAY_MS = 250             # 文件粘贴后处理下一项的间隔(ms)
PASTE_ENTER_DELAY_MS = 120            # 分段回车发送后处理下一段的间隔(ms)
SEGMENT_SPLIT_MARKER = '[分段]'       # 话术内多条连续发送的分段标记
BACKUP_TIME_DEFAULT = '12:00'
BACKUP_KEEP_DEFAULT = 10
BACKUP_KEEP_MIN = 1
BACKUP_KEEP_MAX = 100
SETTINGS_DOCK_POSITION_DEFAULT = '右侧'
SETTINGS_DOCK_WIDTH_DEFAULT = 260
SETTINGS_DOCK_WIDTH_MIN = 120
SETTINGS_DOCK_WIDTH_MAX = 600
SETTINGS_DOCK_HEIGHT_DEFAULT = 420
SETTINGS_DOCK_HEIGHT_MIN = 200
SETTINGS_DOCK_HEIGHT_MAX = 1600
AI_BASE_URL_DEFAULT = 'https://api.deepseek.com'
AI_MODEL_DEFAULT = 'deepseek-flash'

ENTRY_COLORS = (
    ('', '无颜色'),
    ('#285b79', '海蓝'),
    ('#2e7d32', '翠绿'),
    ('#d97706', '琥珀'),
    ('#c62828', '朱红'),
    ('#6a1b9a', '紫罗兰'),
    ('#00838f', '青碧'),
    ('#ad1457', '玫红'),
    ('#4e342e', '咖啡'),
    ('#455a64', '铁灰'),
    ('#4338ca', '靛蓝'),
    ('#2563eb', '群青'),
    ('#38bdf8', '晴空蓝'),
    ('#0f766e', '松石绿'),
    ('#65a30d', '新芽绿'),
    ('#84a98c', '鼠尾草绿'),
    ('#eab308', '金黄'),
    ('#ea580c', '柿橙'),
    ('#fb7185', '珊瑚粉'),
    ('#a78bfa', '薰衣草紫'),
    ('#78716c', '岩灰'),
)
