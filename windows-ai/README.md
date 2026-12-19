# TouchWiz Access Windows AI helper

This x64 console helper uses the Windows App SDK 2.7.2 Image Description API. It reads a PNG through stdin and generates its description on the device using Windows. It requires Windows 11 with the Windows App Runtime 2.7.2 or later and supported hardware. The MSIX carries the helper’s .NET runtime. [Windows image description API](https://learn.microsoft.com/en-us/windows/ai/apis/image-description)

## Build the MSIX

Use the .NET 10 SDK, the Windows SDK MakeAppx tool, and PowerShell. Run these commands from this directory.


```powershell
.\build.ps1
.\build.ps1 -SigningCertificateThumbprint CERTIFICATE_THUMBPRINT
.\build.ps1 -UnsignedDevelopment
```

The normal artifact is `TouchWizAccess.WindowsAI.msix` and has package family `TouchWizAccess.WindowsAI_3bc848jh1njap`. Without a signing certificate it is ready for signing. The package publisher is `CN=TouchWiz Access` and must match the certificate subject.

The unsigned development artifact is `TouchWizAccess.WindowsAI.unsigned-dev.msix` and has package family `TouchWizAccess.WindowsAI_mw7wbm852vr0r`. Windows requires administrator approval for installing an executable unsigned package for all users. Use this flavor for development testing. The build itself does not install packages, prepare models, or change Windows settings. [Unsigned MSIX requirements](https://learn.microsoft.com/windows/msix/package/unsigned-package)

## Console interface

After installation, invoke the registered `TouchWizWindowsAI.exe` alias. It writes one UTF-8 JSON line to stdout.

- `status` checks model availability.
- `describe` reads up to 8 MiB of binary PNG data and returns `{"status":"ok","description":"…"}` after successful inference. Close stdin after writing the data.
- `prepare` prepares the model after stdin reaches EOF without any input. Invoke it only after the user consents to any model download.

Other statuses are `ready`, `notReady`, `unsupported`, `hardwareUnsupported`, `osUpdateNeeded`, `disabled`, `capabilityMissing`, `unavailable`, `invalidImage`, and `error`. A successful description is capped at 8000 UTF-16 code units. Availability and description do not install models.

The PNG input checks can be run without installing the MSIX.


```powershell
dotnet run --project .\tests\PngInput.Tests.csproj -c Release
```
