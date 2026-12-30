# NBT-Evo SSH Unlocker

A small, user-friendly GUI that enables debug access (SSH / telnet / qconn) on a
BMW **NBT-Evo** head unit. It flashes a patched `starter.cfg` (OPT_DEBUG
`STOP` -> `RUN`) directly to the unit's live partition over the diagnostic
network, and can also restore the stock config.

> **Black screen or missing audio after an attempt?** Stop flashing. Even a
> failure before file transfer can leave the head unit (HU) in a different
> energy mode. **Restore factory (revert)** starts another flash.
> [Check transport mode first](#black-screen-or-missing-audio).

## Black screen or missing audio

Users in [#3](https://github.com/Xayanix/nbt-evo-ssh-unlocker/issues/3),
[#6](https://github.com/Xayanix/nbt-evo-ssh-unlocker/issues/6) and
[#7](https://github.com/Xayanix/nbt-evo-ssh-unlocker/issues/7)
reported active HU fault `026300` (transport mode). Some recovered through
BMW ISTA's **Delete transport mode** service function. A black screen can have
other causes, including an incompatible or incomplete file write.

1. Park the vehicle and use regulated battery support. Keep the ENET cable
   connected and close other diagnostic tools. Never interrupt programming.
2. Open the GUI, click **Detect** or enter the gateway IP, then click **Test**.
   This reads the VIN, diagnostic session, energy and extended modes, and checks
   for active `026300`. A VIN alone only confirms communication.
3. If the HU reports active `026300` or residual flash energy (`03`), check the
   gateway address and select **Exit transport mode**. Type `EXIT` to confirm.
   Leave the flash checkbox unchecked. The HU may restart.
4. Verify the display, audio and normal sleep behavior. If the HU refuses the
   request (`NRC 0x22`), a reading stays unknown, or symptoms persist, stop.
   Save the log, redact the VIN before sharing it and use BMW ISTA or contact
   a qualified technician.

Recovery only targets the HU. It requires the default diagnostic session and
complete mode and fault readings. It skips changes if the HU already reports
normal operation. It never writes a file or clears stored faults. The checks
require `session=01 energy=00 extended=00 026300=inactive` after recovery.
They cannot confirm that the screen works or that a file is intact. A refused
mode change stops recovery without a forced reset or a direct fallback write.

The recovery changes have offline tests (`python -m unittest -v`). They
still need validation on hardware.

---

## What it does

- Reaches the HU flash bootloader over BMW **HSFZ** (TCP 6801; discovery via
  UDP broadcast on 6811).
- Performs UDS `SecurityAccess 0x27` Level 3 using the inlined L3 key.
- Writes the OPT_DEBUG `starter.cfg` with **LIVE-DIRECT** file copy (no
  signature record, so the SWDL signature check is bypassed).
- After the reboot, `sshd` (22), `telnetd` (23) and `qconn` (8000) come up as
  **root** over OBD/ENET.

The bundled configuration comes from **NBT-Evo 007.051.002**. The tool cannot
verify firmware compatibility. Users have reported failures on `007.xxx`
units too. **Do not use on an earlier NBT or a `001_05x` unit.**

---

## Requirements

- Windows 10/11 (the GUI uses Tkinter, which ships with Python on Windows).
- Python 3.12 (any recent Python 3 works).
- ENET/OBD cable and a network adapter with a `169.254.x.x` link-local address.
- The HU powered and reachable (ignition/terminal state as required by your setup).
- Allow Python through the Windows firewall when prompted.

Install Python with winget if needed:

```powershell
winget install --id Python.Python.3.12 -e --source winget
```

Then open a **new** terminal so `python` / `py` resolve to the new install.

---

## Quick start

1. Put both files in the same folder:
   - `nbt_ssh_unlock_gui.py` (the GUI)
   - `nbt_optdebug_flash.py` (the flasher it wraps)
2. Start the GUI:
   - double-click `Start_SSH_Unlock.bat`, or
   - run `python nbt_ssh_unlock_gui.py`
3. Click **Offline self-test** first. You should see `ALL PASS`.
4. Connect the ENET cable and make sure your adapter has a `169.254.x.x` address.
5. Click **Detect** (or type the gateway IP) and then **Test**. An unknown
   or abnormal HU state blocks both flash actions. Passing these checks
   does not establish firmware compatibility.
6. Tick **I understand the risk**.
7. Click **Unlock SSH** and type `UNLOCK` to confirm.
8. Wait ~50 seconds for the HU to reboot, then connect:

   ```
   ssh root@169.254.199.119
   ```

   Ports `22`, `23` (telnet) and `8000` (qconn) are open; user `root`, no password.

---

## Restoring the factory config

Revert writes the bundled stock file. It cannot restore a backup of your
original file. For a black screen, follow [the recovery checks](#black-screen-or-missing-audio).
To close SSH on a working unit:

1. Connect to the unit the same way.
2. Tick the safety checkbox.
3. Click **Restore factory (revert)** and type `REVERT`.
4. Wait for the reboot and verify that SSH/telnet/qconn are closed.

## Advanced fields

Leave these at their defaults unless you know what you are doing.

| Field | Default | Meaning |
| --- | --- | --- |
| Gateway address | *(empty)* | Empty triggers discovery for Test and flash actions, with fallback to `169.254.199.99`. Recovery requires a visible address. |
| Port | `6801` | HSFZ diagnostic port. |
| LBN (hex) | `0` | Logical block number for erase / checkMemory. |
| Tester ID (hex) | `00000000` | UDS tester address used in the L3 seed signature. |
| Controller (hex) | `00001ffd` | Bootloader controller ID (NBT-Evo BTLD `00001FFD`). |
| Fingerprint (hex) | `00` x 13 | Fingerprint written with `2E F15A`. |
| Reset timeout (s) | `50` | How long to wait for the HU to reappear in programming session. |

---

## How it works (short version)

1. Enter the flash bootloader: `10 03` -> `31 01 0F0C 03` (EnergyMode=Flash) ->
   `10 02` (programming session). The HU reboots into the bootloader.
2. Authenticate with `27 11` / `27 12`. The key is the L3 BMWSigVerify signature
   over `MD5([UserID][Controller][seed])` (RSA-1024, e=3).
3. SWDL write: `31 FF00` erase, `34` requestDownload, `36` transferData,
   `37` transferExit, `31 0202` checkMemory.
4. The container targets `/fs/sda0/opt/sys/etc/starter.cfg` **LIVE-DIRECT** and
   carries no signature record, so it is applied to the running filesystem.
5. On exit, restore communication and fault recording before clearing the modes.
   Check mode readbacks before any reset and verify the resulting HU state.

The offline **self-test** verifies the L3 key modulus hash, signs test seeds,
and checks the SHA-256 of both inlined containers before any car is touched.

---

## Troubleshooting

| Symptom | Fix |
| --- | --- |
| `No gateway detected` | Check the ENET cable, adapter link-local address (`169.254.x.x`), and firewall. |
| Detect works but **Test** fails | Confirm the gateway IP/port and that nothing blocks TCP 6801. |
| Flash aborted | Save the log. File state depends on when the operation stopped. Check the HU modes before doing anything else. |
| Black screen, no audio or active `026300` | [Check transport mode](#black-screen-or-missing-audio). Avoid further flashes. |
| Self-test fails | One of the bundled blobs/key is corrupted; re-download the tool. |

---

## Background

Unlike FDL coding, FSC coding requires a certificate signed by BMW that the NBT
checks against a public key stored on the device. One way to make the unit
accept a self-signed FSC is to replace the on-device public key with your own
CA, then sign FSCs yourself. Enabling SSH is the first step: it gives write
access to the filesystem so the CA modulus can be replaced, after which e-sys
can apply your own FSC codes. See the original reversing notes in the repository
history for the certificate-format details.

---

## Disclaimer

This project is for research and personal use on hardware you own. You are
responsible for complying with local laws and for any damage to your vehicle or
head unit. There is no warranty.
