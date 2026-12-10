---
name: ssh-key-recovery
description: 沙箱重启后 ~/.ssh 被清空导致 GitHub 推拉失败时的诊断与重建流程。症状是 git ls-remote 挂起超时或 Permission denied，需重新生成 key、走 443 端口隧道并重注册 deploy key。
---

# SSH key 重建（沙箱重启后失效）

## 症状与判别

- `git fetch / git ls-remote / git push` 长时间无响应后超时，或 `ssh -T git@github.com` 返回 `Permission denied (publickey)`
- 先分层判别，别把网络慢当成 key 失效，也别把 key 失效当成网络故障：
  1. `ls -la ~/.ssh/`——目录为空或不存在 = **key 被清**（沙箱重启会清 `~/.ssh` 和 `/tmp`）
  2. `timeout 20 ssh -T git@github.com`——收到 `Permission denied (publickey)` 说明**网络通、key 未注册**；纯超时则是网络慢（GitHub 链路偶发很慢，keyscan 要给 45 秒以上）
  3. 本环境 22 端口被封，必须走 `ssh.github.com:443`（DNS 对 github.com 走内网 NLB，慢但能用）

## 重建步骤

```bash
# 1. 生成新 key（无口令，注释带任务名便于在 GitHub 识别）
mkdir -p ~/.ssh && chmod 700 ~/.ssh
ssh-keygen -t ed25519 -C "cua-task-<任务名>" -f ~/.ssh/id_ed25519 -N "" -q

# 2. 扫 host key（要给足超时；校验 ED25519 指纹与官方一致）
timeout 45 ssh-keyscan -p 443 ssh.github.com > ~/.ssh/known_hosts
chmod 644 ~/.ssh/known_hosts
ssh-keygen -lf ~/.ssh/known_hosts
# ED25519 官方指纹：SHA256:+DiY3wvvV6TuJJhbpZisF/zLDA0zPMSvHdkr4UvCOqU

# 3. 写 ~/.ssh/config（github.com 走 ssh.github.com:443）
cat > ~/.ssh/config <<'EOF'
Host github.com
    HostName ssh.github.com
    Port 443
    User git
    IdentityFile ~/.ssh/id_ed25519
    IdentitiesOnly yes
    StrictHostKeyChecking yes
    UserKnownHostsFile ~/.ssh/known_hosts
EOF
chmod 600 ~/.ssh/config
```

## 注册新公钥

把 `~/.ssh/id_ed25519.pub` 内容发给标注专家，在仓库
`Settings → Deploy keys → Add deploy key` 添加并**勾选 Allow write access**
（不勾则无法 push）。账号级 `Settings → SSH keys` 也可以，但 deploy key 权限最小。

注册后用 `timeout 60 ssh -T git@github.com` 验证，返回
`Hi afarfabula! You've successfully authenticated` 即恢复。

## 注意

- git 远端操作一律给足超时（60-90 秒）：这条链路 TLS/SSH 握手偶发极慢，短超时会误判成断网
- 外层 `/workspace/task` 是包装仓库，别把 origin 加到外层（会误把包装结构推上任务仓库）；同步对象是 `harbor-task` 内层仓库
