
# === user-shell-config (do not edit marker) ===
# Added by install-arch.sh setup. Plugins via zinit; prompt via Starship.

# ── Zinit ────────────────────────────────────────────────
ZINIT_HOME="${XDG_DATA_HOME:-$HOME/.local/share}/zinit/zinit.git"
[[ -d $ZINIT_HOME ]] || git clone https://github.com/zdharma-continuum/zinit.git "$ZINIT_HOME"
source "$ZINIT_HOME/zinit.zsh"

# Initialize zsh completion BEFORE fzf-tab (it depends on _complete being defined)
autoload -Uz compinit && compinit

zinit light zsh-users/zsh-autosuggestions
zinit light zsh-users/zsh-syntax-highlighting
zinit light Aloxaf/fzf-tab

# ── Aliases ──────────────────────────────────────────────
alias ls='eza --icons --group-directories-first'
alias ll='eza -lah --icons --group-directories-first'
alias cat='bat --style=plain'
alias grep='rg'
alias find='fd'
alias cd='z'

# ── Init ─────────────────────────────────────────────────
eval "$(starship init zsh)"
eval "$(zoxide init zsh)"
eval "$(fzf --zsh)"
