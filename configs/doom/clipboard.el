;;; clipboard.el --- Terminal-safe visual copying -*- lexical-binding: t; -*-

;; Ghostty owns Cmd+C for terminal selections. Keep that behavior in shell and
;; Codex panes; use the native Doom leader for editor selections instead.
(require 'evil)
(require 'rect)

(evil-define-command dotfiles/copy-visual-to-clipboard ()
  "Copy Evil's complete visual selection without changing the kill ring.
Character, line and block selections use Evil's expanded range. Leave the
selection, buffer and ordinary Evil yank bindings unchanged."
  :keep-visual t
  :repeat nil
  (interactive)
  (unless (evil-visual-state-p)
    (user-error "Select text in Evil visual mode first"))
  (let* ((range (evil-visual-range))
         (beg (nth 0 range))
         (end (nth 1 range))
         (text (if (eq (nth 2 range) 'block)
                   (mapconcat #'identity (extract-rectangle beg end) "\n")
                 (buffer-substring-no-properties beg end))))
    (simpleclip-set-contents text)
    (message "Copied visual selection to macOS clipboard")))

(defvar dotfiles-clipboard--installed nil)
(defvar dotfiles-clipboard--previous-binding nil)

(defun dotfiles-clipboard-copy-mouse-selection-a (&rest _)
  "Copy a completed mouse selection without changing the kill ring.
Evil finalizes drags synchronously; ordinary Emacs finalizes them in
`mouse-set-region'. Plain clicks and keyboard selections copy nothing."
  (unless (minibufferp)
    (condition-case nil
        (cond
         ((evil-visual-state-p)
          (dotfiles/copy-visual-to-clipboard))
         ((and (use-region-p) (< (region-beginning) (region-end)))
          (simpleclip-set-contents
           (buffer-substring-no-properties (region-beginning) (region-end)))
          (message "Copied mouse selection to macOS clipboard")))
      (error (message "Mouse selection could not be copied; use SPC y to retry")))))

(defun dotfiles-clipboard-install ()
  "Install visual and mouse copying, refusing an unrelated leader binding."
  (unless (boundp 'doom-leader-map)
    (error "Doom's leader map is unavailable"))
  (let ((current (lookup-key doom-leader-map (kbd "y"))))
    (unless (or (null current) (eq current #'dotfiles/copy-visual-to-clipboard))
      (error "Doom SPC y is already bound; review the clipboard conflict"))
    (unless dotfiles-clipboard--installed
      (setq dotfiles-clipboard--previous-binding current))
    (map! :leader :desc "Copy visual selection to macOS clipboard"
          "y" #'dotfiles/copy-visual-to-clipboard)
    (dolist (command '(evil-mouse-drag-region mouse-set-region))
      (unless (advice-member-p #'dotfiles-clipboard-copy-mouse-selection-a command)
        (advice-add command :after #'dotfiles-clipboard-copy-mouse-selection-a)))
    (setq dotfiles-clipboard--installed t)))

(defun dotfiles-clipboard-uninstall ()
  "Remove our copying; never replace a subsequent user binding."
  (interactive)
  (when (eq (lookup-key doom-leader-map (kbd "y")) #'dotfiles/copy-visual-to-clipboard)
    (define-key doom-leader-map (kbd "y") dotfiles-clipboard--previous-binding))
  (dolist (command '(evil-mouse-drag-region mouse-set-region))
    (advice-remove command #'dotfiles-clipboard-copy-mouse-selection-a))
  (setq dotfiles-clipboard--installed nil))

(use-package! simpleclip
  :demand t
  :config
  ;; s-c is a PACKAGE default, not a user shortcut. Retire only that override;
  ;; native GUI Command keys and simpleclip's cut/paste bindings stay intact.
  (setq simpleclip-copy-keystrokes (remove "s-c" simpleclip-copy-keystrokes))
  (when (eq (lookup-key simpleclip-mode-map (kbd "s-c")) #'simpleclip-copy)
    (define-key simpleclip-mode-map (kbd "s-c") nil))
  ;; Enabling an already-active simpleclip mode overwrites its saved Emacs
  ;; clipboard functions. Keep reloads idempotent for the running daemon.
  (unless (bound-and-true-p simpleclip-mode)
    (simpleclip-mode 1))
  (dotfiles-clipboard-install))
(provide 'dotfiles-clipboard)
;;; clipboard.el ends here
