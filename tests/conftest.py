import logging
import os


os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
logging.getLogger('QuickReply').addHandler(logging.NullHandler())

import pytest
from PyQt6.QtWidgets import QApplication


@pytest.fixture(scope='session')
def qapp():
    app = QApplication.instance() or QApplication([])
    from widgets.app_ui import configure_application_ui
    configure_application_ui(app)
    return app
