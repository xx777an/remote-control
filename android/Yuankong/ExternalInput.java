package cn.xjann.remote;

import android.view.KeyEvent;
import android.view.MotionEvent;

/** Maps Android physical keyboard/mouse events to Windows VK / mouse buttons. */
final class ExternalInput {
    private ExternalInput() {}

    static int keyToVk(KeyEvent e) {
        int k = e.getKeyCode();
        if (k >= KeyEvent.KEYCODE_A && k <= KeyEvent.KEYCODE_Z) return 65 + (k - KeyEvent.KEYCODE_A);
        if (k >= KeyEvent.KEYCODE_0 && k <= KeyEvent.KEYCODE_9) return 48 + (k - KeyEvent.KEYCODE_0);
        if (k >= KeyEvent.KEYCODE_F1 && k <= KeyEvent.KEYCODE_F12) return 112 + (k - KeyEvent.KEYCODE_F1);
        if (k >= KeyEvent.KEYCODE_NUMPAD_0 && k <= KeyEvent.KEYCODE_NUMPAD_9) return 96 + (k - KeyEvent.KEYCODE_NUMPAD_0);
        switch (k) {
            case KeyEvent.KEYCODE_ENTER: return 13;
            case KeyEvent.KEYCODE_NUMPAD_ENTER: return 13;
            case KeyEvent.KEYCODE_DEL: return 8;
            case KeyEvent.KEYCODE_FORWARD_DEL: return 46;
            case KeyEvent.KEYCODE_TAB: return 9;
            case KeyEvent.KEYCODE_SPACE: return 32;
            case KeyEvent.KEYCODE_ESCAPE: return 27;
            case KeyEvent.KEYCODE_DPAD_LEFT: return 37;
            case KeyEvent.KEYCODE_DPAD_UP: return 38;
            case KeyEvent.KEYCODE_DPAD_RIGHT: return 39;
            case KeyEvent.KEYCODE_DPAD_DOWN: return 40;
            case KeyEvent.KEYCODE_MOVE_HOME: return 36;
            case KeyEvent.KEYCODE_MOVE_END: return 35;
            case KeyEvent.KEYCODE_PAGE_UP: return 33;
            case KeyEvent.KEYCODE_PAGE_DOWN: return 34;
            case KeyEvent.KEYCODE_INSERT: return 45;
            case KeyEvent.KEYCODE_SHIFT_LEFT: case KeyEvent.KEYCODE_SHIFT_RIGHT: return 16;
            case KeyEvent.KEYCODE_CTRL_LEFT: case KeyEvent.KEYCODE_CTRL_RIGHT: return 17;
            case KeyEvent.KEYCODE_ALT_LEFT: case KeyEvent.KEYCODE_ALT_RIGHT: return 18;
            case KeyEvent.KEYCODE_META_LEFT: case KeyEvent.KEYCODE_META_RIGHT: return 91;
            case KeyEvent.KEYCODE_CAPS_LOCK: return 20;
            case KeyEvent.KEYCODE_NUM_LOCK: return 144;
            case KeyEvent.KEYCODE_SCROLL_LOCK: return 145;
            case KeyEvent.KEYCODE_SYSRQ: return 44;
            case KeyEvent.KEYCODE_BREAK: return 19;
            case KeyEvent.KEYCODE_COMMA: return 188;
            case KeyEvent.KEYCODE_PERIOD: return 190;
            case KeyEvent.KEYCODE_SEMICOLON: return 186;
            case KeyEvent.KEYCODE_APOSTROPHE: return 222;
            case KeyEvent.KEYCODE_SLASH: return 191;
            case KeyEvent.KEYCODE_BACKSLASH: return 220;
            case KeyEvent.KEYCODE_LEFT_BRACKET: return 219;
            case KeyEvent.KEYCODE_RIGHT_BRACKET: return 221;
            case KeyEvent.KEYCODE_MINUS: return 189;
            case KeyEvent.KEYCODE_EQUALS: return 187;
            case KeyEvent.KEYCODE_GRAVE: return 192;
            case KeyEvent.KEYCODE_AT: return 50;
            case KeyEvent.KEYCODE_POUND: return 51;
            case KeyEvent.KEYCODE_STAR: return 56;
            case KeyEvent.KEYCODE_PLUS: return 107;
            case KeyEvent.KEYCODE_NUMPAD_DIVIDE: return 111;
            case KeyEvent.KEYCODE_NUMPAD_MULTIPLY: return 106;
            case KeyEvent.KEYCODE_NUMPAD_SUBTRACT: return 109;
            case KeyEvent.KEYCODE_NUMPAD_ADD: return 107;
            case KeyEvent.KEYCODE_NUMPAD_DOT: return 110;
            case KeyEvent.KEYCODE_VOLUME_UP: return 175;
            case KeyEvent.KEYCODE_VOLUME_DOWN: return 174;
            case KeyEvent.KEYCODE_VOLUME_MUTE: return 173;
            case KeyEvent.KEYCODE_MEDIA_PLAY_PAUSE: return 179;
            case KeyEvent.KEYCODE_MEDIA_NEXT: return 176;
            case KeyEvent.KEYCODE_MEDIA_PREVIOUS: return 177;
            default: return 0;
        }
    }

    static int mouseButton(int actionButton) {
        if (actionButton == MotionEvent.BUTTON_PRIMARY) return 0;
        if (actionButton == MotionEvent.BUTTON_SECONDARY) return 1;
        if (actionButton == MotionEvent.BUTTON_TERTIARY) return 2;
        return -1;
    }

    /** Android gamepad key code -> XUSB_GAMEPAD_* button bit. */
    static int gamepadButton(int k) {
        switch (k) {
            case KeyEvent.KEYCODE_BUTTON_A: return 0x1000;
            case KeyEvent.KEYCODE_BUTTON_B: return 0x2000;
            case KeyEvent.KEYCODE_BUTTON_X: return 0x4000;
            case KeyEvent.KEYCODE_BUTTON_Y: return 0x8000;
            case KeyEvent.KEYCODE_BUTTON_L1: return 0x0100;
            case KeyEvent.KEYCODE_BUTTON_R1: return 0x0200;
            case KeyEvent.KEYCODE_BUTTON_THUMBL: return 0x0040;
            case KeyEvent.KEYCODE_BUTTON_THUMBR: return 0x0080;
            case KeyEvent.KEYCODE_BUTTON_START: return 0x0010;
            case KeyEvent.KEYCODE_BUTTON_SELECT: return 0x0020;
            case KeyEvent.KEYCODE_BUTTON_MODE: return 0x0400;
            case KeyEvent.KEYCODE_DPAD_UP: return 0x0001;
            case KeyEvent.KEYCODE_DPAD_DOWN: return 0x0002;
            case KeyEvent.KEYCODE_DPAD_LEFT: return 0x0004;
            case KeyEvent.KEYCODE_DPAD_RIGHT: return 0x0008;
            default: return 0;
        }
    }
}