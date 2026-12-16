---
name: vps
description: Production VPS (Contabo) access and hardening state
type: project
---
# Production VPS (Contabo)

- 2026-12-16: Contabo VPS, IP `173.249.14.4`, hostname `vmi3847549`, Ubuntu 24.04.5 LTS, 6 vCPU / 11 GB RAM / 193 GB disk.
- SSH: key-only (password login off via `/etc/ssh/sshd_config.d/00-hardening.conf`; `PermitRootLogin prohibit-password`, `MaxAuthTries 3`). Port 22.
- Users: `root` and `deploy` (sudo NOPASSWD via `/etc/sudoers.d/90-deploy`), both with the key `nrgiftshop-vps`. The cloud `ubuntu` user is password-locked with empty `authorized_keys`.
- The private key lives only on the PC that made it: `C:\Users\Hridoy\.ssh\nrgiftshop_vps` (ed25519, fingerprint `SHA256:4n/2jSYi1lDnB1CvQ3WDOfCj6djbRMiRXXY4Pcc2/ZM`). Another PC needs its own key added to `authorized_keys`; Contabo VNC console is the fallback.
- Host key fingerprint (ED25519): `SHA256:0lpmfCiNpGR7PXHzYdtYSma2UcsP3MxtRKMgFOichSg`.
- Firewall `ufw`: deny incoming except 22, 80, 443. Note for plan-015: Docker-published ports bypass ufw; publish only on 127.0.0.1 behind Caddy.
- `fail2ban` sshd jail (systemd backend): 5 tries / 10 min → 1 h ban. `unattended-upgrades` enabled.
- Docker not installed yet (plan-015).
- Connect test: `ssh -i ~/.ssh/nrgiftshop_vps -o IdentitiesOnly=yes root@173.249.14.4`.
- Never ask for or store the root password; the owner keeps it for the VNC console.
