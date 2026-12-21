"""Compatibility interface for the offline edition."""
class VirtualHoverError(RuntimeError):
    pass


def frida_problem():
    return "Bản Offline không hỗ trợ Frida, rê ảo và chế độ không dùng chuột của Túi B."


def unavailable(*args, **kwargs):
    raise VirtualHoverError(frida_problem())


describe_messages = format_trace = message_delta = unavailable


class VirtualHoverHook:
    def __init__(self, log):
        pass

    attach = hover = point = unavailable

    def detach(self, *args):
        pass

    release = detach
