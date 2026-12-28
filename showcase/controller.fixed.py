"""Test application. Only a completion for the latest request may clear the transition mute."""


class Controller:
    def __init__(self, user_muted=False):
        self.user_muted = user_muted
        self.pending = None
        self.transition_mute = False

    def start(self, number):
        self.pending = number
        self.transition_mute = True

    def completed(self, number):
        if self.pending == number:
            self.pending = None
            self.transition_mute = False

    def muted(self):
        return self.user_muted or self.transition_mute
