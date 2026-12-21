"""Bind remote input to a window's own output, or the legacy selected output."""
import threading


class InputRoute:
    def __init__(self, selected, rectangle, inject, release):
        self.selected = selected
        self.rectangle = rectangle
        self.inject = inject
        self.release = release

    def output(self, state):
        return state['_fixed'] if '_fixed' in state else self.selected()

    def __call__(self, line, state):
        parts = line.split()
        if not parts:
            return
        cmd = parts[0]
        if cmd == 'n' or parts == ['g', '0']:
            self.inject(line, state)
            return
        index = self.output(state)
        if state.get('_screen') != index:
            if '_screen' in state:
                self.release(state)
            state['_screen'] = index
            state.pop('_rect', None)
            state['_positioned'] = False
        if index is None:
            return
        if cmd == 'p' and len(parts) in (3, 4):
            # The client may append its own send time as a fourth field; only the
            # two coordinates are part of the routing contract.
            try:
                if not all(0 <= int(value) <= 10000 for value in parts[1:3]):
                    return
            except ValueError:
                return
            rect = self.rectangle(index)
            if not rect:
                if state.get('_positioned'):
                    self.release(state)
                state['_positioned'] = False
                return
            state['_rect'] = rect
            self.inject(line, state)
            state['_last_pos'] = line
            state['_positioned'] = True
            return
        if cmd in ('b', 'w') and not state.get('game') and state.get('_positioned'):
            rect = self.rectangle(index)
            if not rect:
                self.release(state)
                state['_positioned'] = False
                return
            if rect != state.get('_rect'):
                state['_rect'] = rect
                self.inject(state['_last_pos'], state)
        if not state.get('_positioned') and cmd in ('b', 'w') and not state.get('game'):
            return
        self.inject(line, state)


class InputOwner:
    """Serialize access to the one Windows desktop pointer and keyboard."""

    def __init__(self, route, release):
        self.route = route
        self.release = release
        self.owner = None
        self.lock = threading.Lock()

    def _drop(self, state):
        if self.owner is state:
            self.release(state)
            state['_positioned'] = False
            self.owner = None

    def disconnect(self, state):
        with self.lock:
            self._drop(state)

    def __call__(self, line, state):
        parts = line.split()
        if not parts:
            return
        with self.lock:
            cmd = parts[0]
            if cmd == 'o':
                self._drop(state)
                value = parts[1] if len(parts) == 2 else ''
                state['_fixed'] = int(value) if value.isascii() and value.isdecimal() and len(value) <= 2 else None
                state.pop('_screen', None)
                state.pop('_rect', None)
                return
            if parts == ['z']:
                self._drop(state)
                return
            if parts == ['n']:
                self.route(line, state)
                return
            if cmd not in ('p', 'r', 'g', 'b', 'w', 'k'):
                return
            index = self.route.output(state)
            if index is None or (state.get('_screen') != index and not self.route.rectangle(index)):
                return
            ending = parts == ['g', '0'] or (cmd in ('b', 'k') and parts[-1] == 'u')
            if self.owner is not state:
                if ending or cmd == 'r':
                    return
                if self.owner is not None:
                    self._drop(self.owner)
                self.owner = state
            if state.get('_screen') not in (None, index):
                self.release(state)
                state.pop('_screen', None)
            self.route(line, state)
