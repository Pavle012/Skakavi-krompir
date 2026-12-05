"""Input mapping: keyboard (rebindable), mouse/touch and gamepads -> game actions."""

import pygame

from game import settings

JUMP = "jump"
PAUSE = "pause"
FULLSCREEN = "fullscreen"
FOCUS_LOST = "focus_lost"

_PAUSE_BUTTONS = (6, 7, 9)  # back/start on common pads


def _key(name: str, fallback: int) -> int:
    try:
        return pygame.key.key_code(name)
    except (ValueError, pygame.error):
        return fallback


class Controls:
    def __init__(self):
        self.jump_key = pygame.K_SPACE
        self.pause_key = pygame.K_ESCAPE
        self.joysticks: dict[int, pygame.joystick.JoystickType] = {}
        self.refresh()
        pygame.joystick.init()
        for index in range(pygame.joystick.get_count()):
            self._add_joystick(index)

    def refresh(self) -> None:
        """Re-read the key bindings from the settings."""
        self.jump_key = _key(settings.get("key_jump"), pygame.K_SPACE)
        self.pause_key = _key(settings.get("key_pause"), pygame.K_ESCAPE)

    def _add_joystick(self, index: int) -> None:
        try:
            joy = pygame.joystick.Joystick(index)
            self.joysticks[joy.get_instance_id()] = joy
        except pygame.error:
            pass

    def classify(self, event: pygame.event.Event):
        """Translate an event into ``JUMP``/``PAUSE``/``FULLSCREEN``/``FOCUS_LOST`` or ``None``."""
        t = event.type
        if t == pygame.JOYDEVICEADDED:
            self._add_joystick(event.device_index)
        elif t == pygame.JOYDEVICEREMOVED:
            self.joysticks.pop(getattr(event, "instance_id", None), None)
        elif t == pygame.KEYDOWN:
            if event.key == pygame.K_F11 or (event.key == pygame.K_RETURN and event.mod & pygame.KMOD_ALT):
                return FULLSCREEN
            if event.key == self.pause_key:
                return PAUSE
            if event.key == self.jump_key:
                return JUMP
        elif t == pygame.MOUSEBUTTONDOWN and event.button == 1:
            return JUMP  # touch screens emit emulated mouse events too
        elif t == pygame.JOYBUTTONDOWN:
            return PAUSE if event.button in _PAUSE_BUTTONS else JUMP
        elif t == pygame.WINDOWFOCUSLOST:
            return FOCUS_LOST
        return None
