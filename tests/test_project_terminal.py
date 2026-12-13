"""Real vterm shells in owned, explicitly sized Doom terminal clients."""
import json
import fcntl
import os
import struct
import subprocess
import termios
import time
import unittest

from doom_harness import DoomHarness


@unittest.skipUnless(os.environ.get('DOTFILES_INTEGRATION') == '1', 'private Doom/vterm terminals')
class ProjectTerminalTests(unittest.TestCase):
    def harness(self):
        h = DoomHarness(personal_config=True, terminal_size=(32, 100))
        self.addCleanup(h.close)
        # Shell behavior is real; do not load personal Fish startup in a fixture.
        config = h.home / '.config/doom/config.el'
        with config.open('a') as file:
            file.write('\n(setq dotfiles-terminal-shell "/bin/sh")\n')
        return h

    def snapshot(self, evaluate):
        return evaluate('''(let* ((buffer (get-buffer (persp-parameter 'dotfiles-terminal-buffer)))
                                 (window (dotfiles-terminal--window buffer)))
          (list :buffer (buffer-name buffer)
            :pid (process-id (get-buffer-process buffer))
            :directory (buffer-local-value 'default-directory buffer)
            :selected (buffer-name (window-buffer (selected-window)))
            :height (and window (window-total-height window))
            :width (and window (window-total-width window))
            :frame-width (frame-width)
            :dedicated (and window (window-dedicated-p window))
            :windows (length (window-list))))''')

    def wait(self, evaluate, expression):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if evaluate(expression):
                return
            time.sleep(.05)
        self.fail('Expected fixture condition: ' + expression)

    def keys(self, evaluate, terminal, keys, condition):
        # Layout-changing commands must run on the client's command loop.
        # An eval client's with-selected-window restores its previous selection
        # after evaluation and can invalidate focus assertions after a split.
        evaluate('(progn (evil-normal-state) t)')
        os.write(terminal, keys)
        self.wait(evaluate, condition)

    def test_project_shells_layout_buffer_switching_and_workspace_isolation(self):
        h = self.harness()
        h.start()
        roots = [h.root / name for name in ['project-a', 'project-b']]
        for root in roots:
            root.mkdir()
            subprocess.run(['git', 'init', '-q', str(root)], check=True, capture_output=True)
            (root / 'nested').mkdir()
            (root / 'nested/example.txt').write_text('fixture file\n')
            h.connect(root)
        a, b = roots
        e = lambda expr: h.frame(a, expr)
        terminal = h.frame_clients[str(a)][1]
        before = self.snapshot(e)
        other = self.snapshot(lambda expr: h.frame(b, expr))
        self.assertEqual(before['height'], 6)
        self.assertEqual(before['width'], before['frame-width'])
        self.assertTrue(before['dedicated'])
        self.assertNotEqual(before['selected'], before['buffer'])
        self.assertNotEqual(before['pid'], other['pid'])
        self.assertEqual(before['directory'], str(a) + '/')
        self.assertEqual(other['directory'], str(b) + '/')

        # Execute shell commands and observe output from the native vterm module.
        e('''(with-current-buffer (persp-parameter 'dotfiles-terminal-buffer)
          (vterm-send-string "printf 'terminal-%s\\n' ready") (vterm-send-return) t)''')
        self.wait(e, '''(with-current-buffer (persp-parameter 'dotfiles-terminal-buffer)
          (string-match-p "terminal-ready" (buffer-string)))''')
        e('(progn (find-file ' + json.dumps(str(a / 'nested/example.txt')) + ') (split-window-right) (balance-windows) t)')
        self.assertEqual(self.snapshot(e)['height'], 6)
        self.assertEqual(self.snapshot(e)['windows'], 3)
        fcntl.ioctl(terminal, termios.TIOCSWINSZ, struct.pack('HHHH', 36, 110, 0, 0))
        self.wait(e, '(= (frame-width) 110)')
        self.assertEqual(self.snapshot(e)['height'], 6)
        self.assertEqual(self.snapshot(e)['width'], 110)

        # The same buffer can be inspected in an ordinary editor window.
        e('(progn (switch-to-buffer (persp-parameter \'dotfiles-terminal-buffer)) t)')
        self.assertEqual(self.snapshot(e)['pid'], before['pid'])
        e('(progn (find-file ' + json.dumps(str(a / 'nested/example.txt')) + ') t)')
        expanded = "(and (frame-parameter nil 'dotfiles-terminal-expanded) t)"
        compact = "(not (frame-parameter nil 'dotfiles-terminal-expanded))"
        self.keys(e, terminal, b' oz', expanded)
        self.assertEqual(self.snapshot(e)['windows'], 1)
        self.assertEqual(self.snapshot(e)['pid'], before['pid'])
        self.keys(e, terminal, b' oz', compact)
        restored = self.snapshot(e)
        self.assertEqual(restored['windows'], 3)
        self.assertEqual(restored['height'], 6)
        self.assertEqual(restored['selected'], 'example.txt')

        # Switching workspaces while expanded first saves the compact layout.
        original = e('(+workspace-current-name)')
        e('(progn (set-persp-parameter \'+workspace-project ' + json.dumps(str(b) + '/') +
          ' (persp-add-new "alternate"))'
          ' (defun dotfiles-test-alternate () (interactive) (+workspace-switch "alternate"))'
          ' (defun dotfiles-test-original () (interactive) (+workspace-switch ' + json.dumps(original) + '))'
          ' (define-key doom-leader-map (kbd "o 8") \'dotfiles-test-alternate)'
          ' (define-key doom-leader-map (kbd "o 9") \'dotfiles-test-original) t)')
        self.keys(e, terminal, b' oz', expanded)
        self.keys(e, terminal, b' o8', '(equal (+workspace-current-name) "alternate")')
        alternate = self.snapshot(e)
        self.assertEqual(alternate['directory'], str(b) + '/')
        self.assertNotIn(alternate['pid'], (before['pid'], other['pid']))
        self.keys(e, terminal, b' o9', '(equal (+workspace-current-name) ' + json.dumps(original) + ')')
        self.assertEqual(self.snapshot(e), restored)
        self.assertEqual(self.snapshot(lambda expr: h.frame(b, expr)), other)

        # Hiding/displaying keeps the shell and its output, including on return.
        visible = '(and (dotfiles-terminal--window (dotfiles-terminal--buffer)) t)'
        self.keys(e, terminal, b' ot', '(not ' + visible + ')')
        self.assertIsNone(self.snapshot(e)['height'])
        self.keys(e, terminal, b' o8', '(equal (+workspace-current-name) "alternate")')
        self.keys(e, terminal, b' o9', '(equal (+workspace-current-name) ' + json.dumps(original) + ')')
        self.assertIsNone(self.snapshot(e)['height'])
        self.keys(e, terminal, b' ot', visible)
        self.assertEqual(self.snapshot(e)['pid'], before['pid'])
        self.assertEqual(self.snapshot(e)['height'], 6)

        # Ordinary `emacs` clients also get the strip without a cdev root.
        h.terminal(h.root, ['/opt/homebrew/bin/emacsclient', '-s', str(h.socket),
                           '-a', '/usr/bin/false', '-t',
                           '--frame-parameters=((dotfiles-test-native . t))'])
        self.wait(h.data, "(and (cl-find-if (lambda (f) (frame-parameter f 'dotfiles-test-native)) (frame-list)) t)")
        native = lambda expr: h.data("(with-selected-frame (cl-find-if (lambda (f) (frame-parameter f 'dotfiles-test-native)) (frame-list)) (with-selected-window (frame-selected-window) " + expr + '))')
        self.wait(native, "(and (persp-parameter 'dotfiles-terminal-buffer) t)")
        self.assertEqual(self.snapshot(native)['height'], 6)

    def test_expanded_client_reconnect_keeps_shell_and_compact_layout(self):
        h = self.harness()
        h.start()
        root = h.root / 'persistent-project'
        root.mkdir()
        h.connect(root)
        e = lambda expr: h.frame(root, expr)
        before = self.snapshot(e)
        self.keys(e, h.frame_clients[str(root)][1], b' oz',
                  "(and (frame-parameter nil 'dotfiles-terminal-expanded) t)")
        # Close the real disposable terminal client, keeping the daemon alive.
        os.write(h.frame_clients[str(root)][1], b'\x18\x03')
        self.wait(h.data, '(not (cl-find ' + json.dumps(str(root) + '/') +
                  ' (frame-list) :key (lambda (f) (frame-parameter f \'cdev-project-root)) :test #\'equal))')
        h.connect(root)
        after = self.snapshot(e)
        self.assertEqual(after['pid'], before['pid'])
        self.assertEqual(after['height'], 6)
        self.assertEqual(after['windows'], 2)
        self.assertEqual(after['selected'], before['selected'])

        # Explicit shell exit leaves scrollback; no silent replacement occurs.
        e('''(with-current-buffer (persp-parameter 'dotfiles-terminal-buffer)
          (vterm-send-string "exit") (vterm-send-return) t)''')
        self.wait(e, "(not (process-live-p (get-buffer-process (persp-parameter 'dotfiles-terminal-buffer))))")
        self.assertTrue(e('(and (get-buffer ' + json.dumps(before['buffer']) + ') t)'))
        self.assertEqual(e('(buffer-name (dotfiles-terminal--buffer))'), before['buffer'])
        self.assertTrue(e("(not (get-buffer-process (persp-parameter 'dotfiles-terminal-buffer)))"))
        e('(progn (kill-buffer (persp-parameter \'dotfiles-terminal-buffer)) t)')
        self.assertTrue(e("(persp-parameter 'dotfiles-terminal-hidden)"))
        self.assertTrue(e('(not (get-buffer ' + json.dumps(before['buffer']) + '))'))
        self.keys(e, h.frame_clients[str(root)][1], b' ot',
                  '(and (dotfiles-terminal--window (dotfiles-terminal--buffer)) t)')
        self.assertNotEqual(self.snapshot(e)['pid'], before['pid'])

    def test_standalone_startup_and_real_leader_keys(self):
        h = self.harness()
        _, terminal = h.start_standalone(h.root)
        e = lambda expr: h.data('(with-selected-window (frame-selected-window) ' + expr + ')')
        self.wait(e, '''(let ((name (persp-parameter 'dotfiles-terminal-buffer)))
          (and name (get-buffer name) (dotfiles-terminal--window (get-buffer name)) t))''')
        self.assertEqual(self.snapshot(e)['height'], 6)
        before = self.snapshot(e)['pid']
        e('(progn (evil-normal-state) t)')
        os.write(terminal, b' oz')
        self.wait(e, "(and (frame-parameter nil 'dotfiles-terminal-expanded) t)")
        self.assertEqual(self.snapshot(e)['windows'], 1)
        os.write(terminal, b'\x1b oz')
        self.wait(e, "(not (frame-parameter nil 'dotfiles-terminal-expanded))")
        self.assertEqual(self.snapshot(e)['height'], 6)
        self.assertEqual(self.snapshot(e)['pid'], before)
