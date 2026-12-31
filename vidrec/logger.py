import logging
import sys
import os
from datetime import date


# vidctl: default under XDG state (hotkeys have no meaningful cwd); LOG_DIR still overrides
LOG_DIR = os.environ.get('LOG_DIR') or os.path.join(
    os.environ.get('XDG_STATE_HOME') or os.path.expanduser('~/.local/state'), 'vidrec', 'logs')

class MyLogger(logging.Logger):
    """
    Default:
        TRACE - INFO (+CRITICAL): STDOUT
        WARNING+: STDERR
        INFO+: LOG FILE
    SEE: env.sh for bash logging conventions
    """

    TRACE = 5
    logging.addLevelName(TRACE, "TRACE")
    def trace(self, msg, *args, **kwargs):
        if self.isEnabledFor(self.TRACE):
            kwargs.setdefault("stacklevel", 2)   # fix: report trace()'s caller, not this line
            self._log(self.TRACE, msg, args, **kwargs)

    # xxx just use INFO (SEE: env.sh)
    #SUCCESS = 25
    #logging.addLevelName(SUCCESS, "SUCCESS")
    #def success(self, msg, *args, **kwargs):
    #    if self.isEnabledFor(self.SUCCESS):
    #        self._log(self.SUCCESS, msg, args, **kwargs)

    @staticmethod
    def create(name=__name__):
        """
        Construct a fully configured MyLogger instance.
        """

        # Ensure getLogger returns MyLogger instances
        logging.setLoggerClass(MyLogger)

        logger = logging.getLogger(name)
        logger.setLevel(MyLogger.TRACE)

        # Prevent duplicate handler attaching
        if not logger.handlers:
            # log format:
            fmt = logging.Formatter(
                "%(name)s | %(asctime)s | %(levelname)s | "
                "%(filename)s[%(process)d]:%(funcName)s:%(lineno)d | "
                "%(message)s"
            )

            # stdout handler
            stdout_handler = logging.StreamHandler(stream=sys.stdout)
            stdout_handler.setFormatter(fmt)
            # filter to uphold stdout conventions: <=INFO +CRITICAL
            stdout_handler.addFilter(
                lambda rec: rec.levelno <= logging.INFO or rec.levelno == logging.CRITICAL
            )
            logger.addHandler(stdout_handler)

            # stderr handler
            stderr_handler = logging.StreamHandler(stream=sys.stderr)
            stderr_handler.setFormatter(fmt)
            stderr_handler.setLevel(logging.WARNING)
            # fix: CRITICAL already goes to stdout (above); don't print it twice
            stderr_handler.addFilter(lambda rec: rec.levelno != logging.CRITICAL)
            logger.addHandler(stderr_handler)

            # file handler
            my_date = date.today().isoformat()
            os.makedirs(LOG_DIR, exist_ok=True)
            file_handler = logging.FileHandler(f"{LOG_DIR}/{name}-{my_date}.log")
            file_handler.setFormatter(fmt)
            file_handler.setLevel(logging.INFO)
            logger.addHandler(file_handler)   # fix: was created but never attached

        return logger

# exc_info=True ensures that a Traceback is included
#logger.error(e, exc_info=True)

# the one logger every vidctl module uses
logger = MyLogger.create("vidctl")
