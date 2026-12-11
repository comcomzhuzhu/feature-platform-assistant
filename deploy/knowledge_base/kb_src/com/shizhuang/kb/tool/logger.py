import logging
import logging.handlers
from pathlib import Path

import colorlog

# 日志落盘目录：项目根下的 logs/，.gitignore 已排除 logs/ 与 *.log
# 控制台只保留最近一屏，排查历史问题（尤其是后台任务失败）必须靠文件
LOG_DIR = Path(__file__).resolve().parents[4] / "logs"

_CONSOLE_FORMAT = "%(log_color)s%(asctime)s - %(filename)s:%(lineno)d - %(levelname)s - %(message)s"
# 文件里带 pid：导入/查询是两个进程，排查时要先分清日志来自哪一个
_FILE_FORMAT = "%(asctime)s - %(filename)s:%(lineno)d - %(levelname)s - [pid:%(process)d] %(message)s"
_DATE_FORMAT = "%Y-%m-%d %H:%M:%S"

logger = logging.getLogger()
logger.setLevel(logging.INFO)


def _console_handler() -> logging.Handler:
    handler = colorlog.StreamHandler()
    handler.setFormatter(colorlog.ColoredFormatter(
        _CONSOLE_FORMAT,
        datefmt=_DATE_FORMAT,
        log_colors={
            'DEBUG': 'cyan',
            'INFO': 'green',
            'WARNING': 'yellow',
            'ERROR': 'red',
            'CRITICAL': 'bold_red',
        }
    ))
    return handler


def _file_handler() -> logging.Handler:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    handler = logging.handlers.TimedRotatingFileHandler(
        filename=LOG_DIR / "app.log",
        when="midnight",
        backupCount=14,
        encoding="utf-8",
        # 延迟到第一条日志才建文件，避免空跑时留下 0 字节文件
        delay=True,
    )
    # 轮转后的文件名形如 app.log.2026-10-27
    handler.suffix = "%Y-%m-%d"
    handler.setFormatter(logging.Formatter(_FILE_FORMAT, datefmt=_DATE_FORMAT))
    return handler


def _ensure_handlers() -> None:
    """只装一次。

    所有模块都 `from ... import logger`，模块缓存保证本函数只跑一次；
    但仍按类型判重，防止将来有人在别处 importlib.reload 后日志翻倍。
    """
    if not any(isinstance(h, colorlog.StreamHandler) for h in logger.handlers):
        logger.addHandler(_console_handler())
    if not any(isinstance(h, logging.handlers.TimedRotatingFileHandler) for h in logger.handlers):
        logger.addHandler(_file_handler())


_ensure_handlers()


def get_logger(name: str) -> logging.Logger:
    """按模块取子 logger，日志里能直接看出是哪个模块打的。"""
    return logger.getChild(name)
