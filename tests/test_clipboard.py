"""Real disposable Doom terminals; replace only the clipboard transport.

Never inspect or change the user's macOS clipboard, private config or buffers.
"""
import json
import os
import time
import unittest

from doom_harness import DoomHarness, REPO


@unittest.skipUnless(os.environ.get("DOTFILES_INTEGRATION") == "1", "disposable Doom terminals")
class ClipboardTests(unittest.TestCase):
    def check_selection(self, harness, terminal, evaluate, text, beg, end, kind, expected, direction=1):
        evaluate("(progn (evil-normal-state) (switch-to-buffer (get-buffer-create \"*copy-fixture*\"))"
                 " (erase-buffer) (insert " + json.dumps(text) + ")"
                 " (setq dotfiles-test-copied nil kill-ring '(\"kept\") kill-ring-yank-pointer kill-ring)"
                 " (evil-visual-select " + f"{beg} {end} '{kind} {direction}" + ") t)")
        before = evaluate("(list (buffer-string) kill-ring (point) (mark) (symbol-name evil-state))")
        os.write(terminal[1], b" y")  # actual visual-mode Doom leader sequence
        until = time.monotonic() + 5
        while time.monotonic() < until:
            if evaluate("dotfiles-test-copied") is not None:
                break
            time.sleep(.05)
        self.assertEqual(evaluate("dotfiles-test-copied"), expected)
        self.assertEqual(evaluate("(list (buffer-string) kill-ring (point) (mark) (symbol-name evil-state))"), before)

    def stub_clipboard(self, harness):
        harness.request("(progn (defvar dotfiles-test-copied nil)"
                        " (fset 'simpleclip-set-contents (lambda (text) (setq dotfiles-test-copied text))) t)")

    def cases(self, harness, terminal, evaluate):
        self.assertTrue(evaluate("(bound-and-true-p simpleclip-mode)"))
        self.assertIsNone(evaluate("(lookup-key simpleclip-mode-map (kbd \"s-c\"))"))
        self.assertIsNone(evaluate('(member "s-c" simpleclip-copy-keystrokes)'))
        self.assertEqual(evaluate("(symbol-name (lookup-key simpleclip-mode-map (kbd \"s-v\")))"), "simpleclip-paste")
        self.assertEqual(evaluate("(symbol-name (lookup-key simpleclip-mode-map (kbd \"s-x\")))"), "simpleclip-cut")
        native_super_c = evaluate("(prin1-to-string (lookup-key global-map (kbd \"s-c\")))")
        self.stub_clipboard(harness)
        self.check_selection(harness, terminal, evaluate, "alpha beta\n", 1, 6, "inclusive", "alpha")
        self.check_selection(harness, terminal, evaluate, "alpha beta\n", 1, 6, "inclusive", "alpha", -1)
        self.check_selection(harness, terminal, evaluate, "alpha beta\nsecond\n", 1, 12, "line", "alpha beta\n")
        self.check_selection(harness, terminal, evaluate, "abcde\nfghij\n", 2, 11, "block", "bcd\nghi")
        evaluate("(progn (evil-normal-state) t)")
        self.assertEqual(evaluate("(symbol-name (key-binding (kbd \"y\")))"), "evil-yank")
        # Exercise the unchanged Evil operator and ordinary Emacs kill ring.
        evaluate('(progn (goto-char (point-min)) (setq kill-ring nil) t)')
        os.write(terminal[1], b"yiw")
        until = time.monotonic() + 5
        while time.monotonic() < until and evaluate('(car kill-ring)') != 'abcde':
            time.sleep(.05)
        self.assertEqual(evaluate('(car kill-ring)'), 'abcde')
        self.assertEqual(evaluate('(progn (kill-new "emacs-kill") (list (current-kill 0) (cadr kill-ring)))'),
                         ['emacs-kill', 'abcde'])
        self.assertEqual(evaluate("(condition-case nil (dotfiles/copy-visual-to-clipboard) (user-error \"select first\"))"),
                         "select first")
        # Reload is idempotent; uninstall preserves any later unrelated binding.
        transport_state = evaluate("(mapcar #'prin1-to-string (list interprogram-cut-function interprogram-paste-function simpleclip-saved-icf simpleclip-saved-ipf simpleclip-saved-xsec))")
        harness.request("(load " + json.dumps(str(REPO / "configs/doom/clipboard.el")) + " nil nil t)")
        self.assertEqual(evaluate("(mapcar #'prin1-to-string (list interprogram-cut-function interprogram-paste-function simpleclip-saved-icf simpleclip-saved-ipf simpleclip-saved-xsec))"), transport_state)
        self.assertEqual(evaluate("(prin1-to-string (lookup-key global-map (kbd \"s-c\")))"), native_super_c)
        self.assertEqual(evaluate("(symbol-name (lookup-key doom-leader-map (kbd \"y\")))"),
                         "dotfiles/copy-visual-to-clipboard")
        harness.request("(progn (dotfiles-clipboard-uninstall) t)")
        self.assertIsNone(evaluate("(lookup-key doom-leader-map (kbd \"y\"))"))
        harness.request("(progn (define-key doom-leader-map (kbd \"y\") 'ignore) t)")
        self.assertEqual(evaluate("(condition-case nil (dotfiles-clipboard-install) (error \"conflict\"))"), "conflict")
        self.assertEqual(evaluate("(symbol-name (lookup-key doom-leader-map (kbd \"y\")))"), "ignore")

    def test_persistent_client_visual_copy_and_other_frame_survives(self):
        h = DoomHarness()
        self.addCleanup(h.close)
        h.start()
        roots = [h.root / "a", h.root / "b"]
        for root in roots:
            root.mkdir()
            h.connect(root)
        other = h.frame(roots[1], "(list (+workspace-current-name) (buffer-name))")
        self.cases(h, h.frame_clients[str(roots[0])], lambda expr: h.frame(roots[0], expr))
        self.assertEqual(h.frame(roots[1], "(list (+workspace-current-name) (buffer-name))"), other)

    def test_native_daemon_initializes_clipboard_without_cdev_or_load_flag(self):
        h = DoomHarness()
        self.addCleanup(h.close)
        h.start(project_integration=False)
        self.assertNotIn('--load', h.process.args)
        self.assertIsNone(h.data("(featurep 'dotfiles-cdev)"))
        root = h.root / 'native-project'
        root.mkdir()
        terminal = h.connect(root)
        self.cases(h, terminal, lambda expr: h.frame(root, expr))

    def test_standalone_terminal_doom_visual_copy(self):
        h = DoomHarness()
        self.addCleanup(h.close)
        terminal = h.start_standalone(h.root)
        self.assertIsNone(h.data("(daemonp)"))
        self.assertTrue(h.data("(featurep 'evil)"))
        # Eval clients need the terminal window's buffer explicitly, just as
        # the multi-frame helper does. The process-filter buffer is not a TTY.
        self.cases(h, terminal, lambda expr: h.data("(with-selected-window (frame-selected-window) " + expr + ")"))
        h.request("(kill-emacs)", check=False)  # only our own standalone process

    def mouse_cases(self, harness, terminal, evaluate):
        self.stub_clipboard(harness)
        self.assertTrue(evaluate('(bound-and-true-p xterm-mouse-mode)'))
        evaluate('''(progn
          (switch-to-buffer (get-buffer-create "*mouse-copy-fixture*"))
          (fundamental-mode) (erase-buffer) (insert "alpha beta\\nsecond line\\n")
          (display-line-numbers-mode -1) (set-window-margins nil 0 0)
          (goto-char 1) (evil-normal-state)
          (setq-local double-click-time nil)
          (setq kill-ring '("kept") kill-ring-yank-pointer kill-ring)
          (redisplay t) t)''')

        def position(point):
            # posn-at-point is window-relative. Include its screen origin,
            # especially when a terminal strip sits above the editor window.
            return evaluate('''(let ((xy (posn-x-y (posn-at-point ''' + str(point) + ''')))
                                     (edges (window-pixel-edges)))
              (list (1+ (/ (+ (nth 0 edges) (car xy)) (frame-char-width)))
                    (1+ (/ (+ (nth 1 edges) (cdr xy)) (frame-char-height)))))''')

        def mouse(button, xy, release=False):
            x, y = xy
            os.write(terminal[1], f'\x1b[<{button};{x};{y}{"m" if release else "M"}'.encode())
            time.sleep(.1)

        def drag(start, end, expected, state='normal'):
            evaluate('(progn (evil-normal-state) (setq dotfiles-test-copied nil) t)')
            if state != 'normal':
                evaluate('(progn (evil-' + state + '-state) t)')
            start_xy, end_xy = position(start), position(end)
            mouse(0, start_xy)
            mouse(32, end_xy)
            mouse(0, end_xy, release=True)
            deadline = time.monotonic() + (5 if expected is not None else .4)
            while evaluate('dotfiles-test-copied') is None and time.monotonic() < deadline:
                time.sleep(.05)
            self.assertEqual(evaluate('dotfiles-test-copied'), expected)
            self.assertEqual(evaluate('kill-ring'), ['kept'])
            self.assertEqual(evaluate('(buffer-string)'), 'alpha beta\nsecond line\n')

        # Real terminal mouse packets, not direct calls to our advice.
        drag(1, 5, 'alpha')
        drag(5, 1, 'alpha')
        drag(1, 6, 'alpha', state='insert')
        drag(1, 6, 'alpha', state='emacs')  # native Emacs's exclusive region

        # A click and a keyboard-only visual selection must leave the clipboard alone.
        evaluate("(progn (evil-visual-select 1 6 'inclusive) (setq dotfiles-test-copied \"sentinel\") t)")
        xy = position(8)
        mouse(0, xy)
        mouse(0, xy, release=True)
        self.assertEqual(evaluate('dotfiles-test-copied'), 'sentinel')
        evaluate("(progn (evil-visual-select 1 6 'inclusive) t)")
        self.assertEqual(evaluate('dotfiles-test-copied'), 'sentinel')

        # Removal really restores the previous behavior; repeated installation is safe.
        harness.request('(progn (dotfiles-clipboard-uninstall) t)')
        drag(1, 5, None)
        harness.request('(progn (dotfiles-clipboard-install) (dotfiles-clipboard-install) t)')
        drag(1, 5, 'alpha')

    def test_mouse_selection_in_terminal_client(self):
        h = DoomHarness(personal_config=True)
        self.addCleanup(h.close)
        h.start()
        roots = [h.root / 'mouse-a', h.root / 'mouse-b']
        for root in roots:
            root.mkdir()
            h.connect(root)
        other = h.frame(roots[1], '(list (+workspace-current-name) (buffer-name))')
        self.mouse_cases(h, h.frame_clients[str(roots[0])], lambda expr: h.frame(roots[0], expr))
        self.assertEqual(h.frame(roots[1], '(list (+workspace-current-name) (buffer-name))'), other)

    def test_mouse_selection_in_standalone_terminal(self):
        h = DoomHarness(personal_config=True)
        self.addCleanup(h.close)
        terminal = h.start_standalone(h.root)
        self.mouse_cases(h, terminal, lambda expr: h.data('(with-selected-window (frame-selected-window) ' + expr + ')'))
