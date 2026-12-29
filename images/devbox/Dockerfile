# The image behind ansible/services/devbox.yaml: system packages and sshd only. agent-manager,
# the agent CLIs, aven and mate live in the persistent home, so a Deploy keeps them.
# .github/workflows/image-devbox.yaml builds it, so nothing secret may go in here.
# Arch, since the dotfiles are written for it.
FROM archlinux:base-devel@sha256:b24d40a3edadc14246e3a45f250e92e4f3b64a2ba56d0ba9af91e22e3f5f9dd8

# The pacman packages of the dotfiles' devbox profile (`mate packages list -p devbox`) without vifm's
# desktop viewers and fuse mounts, plus python, rsync, shellcheck, kitty's terminfo and, on the last line,
# the libraries agent-browser's Chrome and terminal-browser need. sudo can't work in the container (no-new-privileges), so a
# new system package goes here.
RUN pacman -Syu --noconfirm --needed \
      7zip age arp-scan bat btop bun coreutils croc dash dialog diffnav direnv docker docx2txt \
      dumptorrent duf dust eza \
      fd ffmpeg fzf gawk git git-delta github-cli gitleaks glow go golangci-lint gopls gron htop \
      imagemagick inetutils iperf3 jq kitty-terminfo kubectl kubectx lazygit less lsof luacheck \
      man-db mise mtr ncdu neovim nmap npm openbsd-netcat openssh perf poppler pyright python \
      python-pipenv resvg ripgrep rsync rust selene shellcheck socat speedtest-cli sshpass strace \
      stylua sudo tldr tmux tree tree-sitter-cli unrar unzip upterm uv vifm vim vivid wget whois \
      worktrunk xz yazi yq zoxide zsh zstd \
      at-spi2-core gtk3 libcups libxcomposite libxdamage libxkbcommon libxrandr \
    && rm -rf /var/cache/pacman/pkg/* /etc/ssh/ssh_host_*

# uid 2000 owns the workspace on the vps. '*' leaves the account without a password but not locked,
# which sshd refuses without PAM.
RUN groupadd -g 2000 sysadm \
    && useradd -u 2000 -g 2000 -M -d /home/sysadm -s /usr/bin/zsh -p '*' sysadm

# Syncthing shares each .git with the other devices, and a gc on one while another writes corrupts it.
RUN git config --system gc.auto 0 && git config --system maintenance.auto false

COPY sshd.conf /etc/ssh/sshd_config.d/10-devbox.conf
COPY entrypoint.sh /usr/local/bin/entrypoint.sh

EXPOSE 22
ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]
