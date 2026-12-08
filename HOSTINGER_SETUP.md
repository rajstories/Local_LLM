# Hostinger installation

The bridge is deployed at `https://srv1853297.hstgr.cloud` and uses your authorized
ChatGPT plan connection. You do not need a Gemini key.

- VPS: `200.141.3.170`, Ubuntu 24.04.
- Service: `screen-agent.service`, running as `agentrunner`.
- Backend: `127.0.0.1:8765`, behind the existing Traefik HTTPS proxy.
- Model: `gpt-6-luna`, low reasoning effort.
- Mac app: `/Users/lxdia/Applications/Xe labs Startup.app`.
- Deployment and reauthorization: [CHATGPT_SETUP.md](CHATGPT_SETUP.md).
- Verification evidence: [VALIDATION.md](VALIDATION.md).

`AGENT_SECRET` is the generated shared authentication key between your Mac and
VPS. It is already configured on both sides. Keep it unchanged and private.
The ChatGPT connection is a separate OAuth session managed by the VPS.

To finish on the Mac:

1. Open **System Settings → Privacy & Security → Screen Recording**. Add
   `/Users/lxdia/Applications/Xe labs Startup.app` with **+** and enable it.
2. Add and enable the same app under **Device Control and Data Access**
   (**Accessibility** on older macOS). Enable Input Monitoring
   too if macOS requests it.
3. Open Xe labs Startup.app after granting permissions. It has no Dock icon or
   startup window.
4. Move the pointer to the display you want captured, hold **Command (⌘)**, and
   press **F8 / Play-Pause**. Press **Esc** to hide the result.

Measured synthetic-image response: 4.45 seconds after tuning. The two-second
acceptance target is not met; complex screenshots may take longer.

For code updates from the project folder:

```sh
./deploy_server.sh srv1853297.hstgr.cloud - - .env \
  --proxy traefik --ssh-key .deployment/hostinger_ed25519
```

The dedicated deployment key is `.deployment/hostinger_ed25519`. That directory
and dotenv files are ignored by Git. This key grants root administration; to
revoke it later, remove its `screen-agent-deploy` public-key entry from
`/root/.ssh/authorized_keys` on the VPS.
