from enum import StrEnum


class RobotBehavior(StrEnum):
    IDLE = "idle"
    NOTICE = "notice"
    LISTEN = "listen"
    THINKING = "thinking"
    SUCCESS = "success"
    ENCOURAGE = "encourage"
    CONFUSED = "confused"
    CELEBRATE = "celebrate"
    GOODBYE = "goodbye"

