# AUTO-GENERATED — DO NOT EDIT
import sys
if not getattr(sys, 'frozen', False):
    import argparse
    import ast
    import atexit
    import base64
    import builtins
    import contextlib
    import copy
    import csv
    import ctypes
    import cv2
    import datetime
    import difflib
    import gc
    import gettext
    import glob
    import hashlib
    import hmac
    import html
    import importlib
    import importlib.util
    import inspect
    import io
    import json
    import locale
    import logging
    import math
    import matplotlib.font_manager
    import matplotlib.pyplot
    import numpy
    import onnxruntime
    import os
    import os.path
    import platform
    import polib
    import psutil
    import pyautogui
    import pyclipper
    import pygit2
    import pyuac
    import pywintypes
    import queue
    import random
    import re
    import requests
    import secrets
    import shutil
    import signal
    import smtplib
    import soundcard
    import stat
    import string
    import subprocess
    import sys
    import tempfile
    import threading
    import time
    import traceback
    import urllib.error
    import urllib.parse
    import urllib.request
    import uuid
    import vgamepad
    import warnings
    import webbrowser
    import websocket
    import win32api
    import win32clipboard
    import win32con
    import win32gui
    import win32ui
    import winreg
    import yaml
    import zipfile
    from PIL import Image, ImageDraw, ImageFont
    from PySide6 import QtCore
    from PySide6.QtCore import QAbstractAnimation, QAbstractListModel, QByteArray, QEasingCurve, QEvent, QEventLoop, QMimeData, QModelIndex, QObject, QPoint, QPointF, QProcess, QPropertyAnimation, QRect, QRectF, QRegularExpression, QRunnable, QSize, QThread, QThreadPool, QTimer, QUrl, Qt, SIGNAL, Signal, Slot
    from PySide6.QtGui import QBrush, QCloseEvent, QColor, QCursor, QDesktopServices, QDrag, QDragEnterEvent, QDragLeaveEvent, QDragMoveEvent, QDropEvent, QEnterEvent, QFont, QFontMetrics, QGuiApplication, QIcon, QImage, QImageReader, QIntValidator, QKeyEvent, QKeySequence, QLinearGradient, QMouseEvent, QPaintEvent, QPainter, QPainterPath, QPen, QPixmap, QRadialGradient, QResizeEvent, QShowEvent, QSyntaxHighlighter, QTextCharFormat, QValidator, QWheelEvent, Qt
    from PySide6.QtMultimedia import QMediaPlayer
    from PySide6.QtMultimediaWidgets import QGraphicsVideoItem
    from PySide6.QtQml import QQmlApplicationEngine
    from PySide6.QtQuick import QQuickWindow
    from PySide6.QtWidgets import QAbstractButton, QAbstractItemView, QAbstractScrollArea, QApplication, QComboBox, QCompleter, QDialog, QFileDialog, QFrame, QGraphicsDropShadowEffect, QGraphicsEffect, QGraphicsOpacityEffect, QGraphicsScene, QGraphicsView, QGridLayout, QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit, QListView, QListWidget, QListWidgetItem, QMessageBox, QPushButton, QScrollArea, QSizePolicy, QSpacerItem, QSpinBox, QStackedWidget, QStyle, QStyledItemDelegate, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget
    from abc import ABC, abstractmethod
    from collections import defaultdict, deque
    from collections.abc import Callable, Iterable, Iterator, Sequence
    from colorama import Fore, Style, init
    from concurrent.futures import Future, ThreadPoolExecutor, TimeoutError
    from contextlib import contextmanager, suppress
    from contextvars import ContextVar, Token, copy_context
    from copy import deepcopy
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import padding
    from ctypes import wintypes
    from ctypes.wintypes import DWORD, HANDLE, RECT, SHORT, UINT, WCHAR, WORD
    from cv2.typing import MatLike
    from dataclasses import asdict, dataclass, field, fields, replace
    from datetime import UTC, datetime, timedelta
    from email.header import Header
    from email.mime.image import MIMEImage
    from email.mime.multipart import MIMEMultipart
    from email.mime.text import MIMEText
    from email.utils import formataddr
    from enum import Enum, IntEnum, StrEnum
    from functools import cached_property, lru_cache, partial, wraps
    from html import escape
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from importlib import metadata
    from io import BytesIO
    from itertools import chain
    from logging import DEBUG
    from logging.handlers import TimedRotatingFileHandler
    from math import gcd, isfinite
    from packaging import version
    from pathlib import Path, PurePosixPath, PureWindowsPath
    from pyautogui import screenshot
    from pygetwindow import Win32Window
    from pygit2 import Blob, Commit, GitError, Oid, Remote, RemoteCallbacks, Repository, Walker, discover_repository, init_repository, settings
    from pygit2.enums import CheckoutStrategy, ConfigLevel, ObjectType, RepositoryState, ResetMode, SortMode
    from pynput import keyboard, mouse
    from pynput.keyboard import Controller, Key
    from qfluentwidgets import Action, BodyLabel, BreadcrumbBar, CaptionLabel, CardWidget, CheckBox, CheckableMenu, ColorDialog, ComboBox, Dialog, DisplayLabel, DoubleSpinBox, EditableComboBox, ExpandSettingCard, FlowLayout, FluentIcon, FluentIconBase, FluentStyleSheet, FluentThemeColor, FluentWindow, FlyoutViewBase, HorizontalFlipView, HorizontalSeparator, HyperlinkButton, HyperlinkCard, IconWidget, ImageLabel, IndeterminateProgressBar, IndicatorPosition, InfoBar, InfoBarIcon, InfoBarManager, InfoBarPosition, LargeTitleLabel, LineEdit, ListItemDelegate, ListWidget, MSFluentWindow, MaskDialogBase, MenuAnimationType, MessageBox, MessageBoxBase, NavigationBar, NavigationBarPushButton, NavigationItemPosition, PillPushButton, PipsPager, PipsScrollButtonDisplayMode, Pivot, PixmapLabel, PlainTextEdit, PopUpAniStackedWidget, PrimaryPushButton, ProgressBar, ProgressRing, PushButton, PushSettingCard, RoundMenu, ScrollArea, SearchLineEdit, SegmentedWidget, SettingCard, SettingCardGroup, SimpleCardWidget, Slider, SpinBox, SplashScreen, SplitTitleBar, StrongBodyLabel, StyleSheetBase, SubtitleLabel, SwitchButton, TableWidget, TeachingTip, TeachingTipTailPosition, TextBrowser, Theme, TitleLabel, ToolButton, ToolTip, ToolTipFilter, ToolTipPosition, TransparentPushButton, TransparentToolButton, VBoxLayout, drawIcon, getFont, isDarkTheme, qconfig, qrouter, setCustomStyleSheet, setFont, setTheme, setThemeColor, themeColor
    from qfluentwidgets.common.animation import BackgroundAnimationWidget, ScaleSlideAnimation
    from qfluentwidgets.common.overload import singledispatchmethod
    from qfluentwidgets.common.smooth_scroll import SmoothMode
    from qfluentwidgets.components.navigation.pivot import PivotItem
    from qfluentwidgets.components.settings.expand_setting_card import GroupSeparator
    from qfluentwidgets.components.settings.setting_card import SettingIconWidget
    from qfluentwidgets.components.widgets.frameless_window import FramelessWindow
    from qfluentwidgets.components.widgets.teaching_tip import TeachTipBubble, TeachingTipManager
    from qfluentwidgets.window.stacked_widget import StackedWidget
    from qframelesswindow import FramelessDialog
    from random import random
    from scipy import signal
    from scipy.fft import irfft, next_fast_len, rfft
    from scipy.io import wavfile
    from scipy.io.wavfile import WavFileWarning
    from scipy.signal import butter, filtfilt, resample_poly
    from scipy.spatial import KDTree
    from shapely.geometry import Polygon
    from shiboken6 import isValid
    from soundcard.mediafoundation import SoundcardRuntimeWarning
    from tempfile import NamedTemporaryFile, TemporaryDirectory
    from threading import Event, Lock, get_ident
    from time import time
    from types import ModuleType, TracebackType
    from typing import Any, Callable, ClassVar, Dict, IO, Iterable, List, Literal, NamedTuple, Optional, ParamSpec, Protocol, TYPE_CHECKING, Tuple, Type, TypeVar, Union, cast
    from urllib.parse import parse_qsl, unquote, urlencode, urljoin, urlparse, urlsplit
    from uuid import uuid4
    from yaml import CSafeLoader, SafeLoader
    from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile
