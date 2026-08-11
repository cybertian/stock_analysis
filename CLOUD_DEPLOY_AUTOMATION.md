# Cloud Deploy Automation

This project uses a split deployment model:

- Docker image: app code and Python dependencies. Rebuild only when code changes.
- Data release: cropped read-only data and precomputed outputs. Upload daily after local refresh.

The automation entry point is:

```powershell
.\scripts\deploy_cloud_app.ps1 -Host <ecs-host-or-ip>
```

Or create `.cloud_deploy.json` from `.cloud_deploy.example.json`, then run:

```powershell
.\scripts\deploy_cloud_app.ps1
```

Daily data-only deployment does the following:

1. Builds a cropped cloud release with `--universe all --years 2`.
2. Creates `.cloud_build\stock_app_data_<latest_date>.tar.gz`.
3. Uploads it to `/opt/stock-app/incoming/` on ECS.
4. Extracts it to `/opt/stock-app/releases/<latest_date>/`.
5. Switches `/opt/stock-app/current` to the new release.
6. Restarts the existing `stock-app` container.
7. Checks `http://127.0.0.1:8765/api/meta/status` on ECS.
8. Deletes old data release directories under `/opt/stock-app/releases`, keeping only the active release.

After completion, visit:

```text
http://<ecs-host-or-ip>:7654/
```

## Common Commands

Daily data release:

```powershell
.\scripts\deploy_cloud_app.ps1 -Host <ecs-host-or-ip>
```

Deploy data and code after app code changes:

```powershell
.\scripts\deploy_cloud_app.ps1 -Host <ecs-host-or-ip> -IncludeCode
```

Replace an existing same-day release:

```powershell
.\scripts\deploy_cloud_app.ps1 -Host <ecs-host-or-ip> -Force
```

Use an existing local cloud build without rebuilding data:

```powershell
.\scripts\deploy_cloud_app.ps1 -Host <ecs-host-or-ip> -SkipBuildRelease
```

Use a different SSH port:

```powershell
.\scripts\deploy_cloud_app.ps1 -Host <ecs-host-or-ip> -SshPort 22
```

Use an SSH key for non-interactive deployment:

```powershell
.\scripts\deploy_cloud_app.ps1 -IdentityFile C:\path\to\your\ssh_key
```

## Defaults

- ECS user: `root`
- ECS app root: `/opt/stock-app`
- Cloud data: all stocks, last 2 years
- Docker container: `stock-app`
- Internal app port: `127.0.0.1:8765`
- Public Nginx port: `7654`

## Notes

- The script uses Windows OpenSSH (`ssh.exe` and `scp.exe`) and will prompt for the ECS password or SSH key passphrase if needed.
- Do not store the root password in `.cloud_deploy.json`. For full automation, use an SSH key and store only the private key path in the config file.
- The cloud app remains read-only for data: `/app/data` and `/app/outputs` are mounted read-only from `/opt/stock-app/current`.
- Watchlists and anchor settings remain persistent in `/opt/stock-app/state`.
- The Dockerfile defaults to Aliyun Debian and PyPI mirrors to keep ECS image builds fast.
