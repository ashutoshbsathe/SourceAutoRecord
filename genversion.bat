set version=
for /f "tokens=* usebackq" %%x in (`git describe --tags 2^>nul`) do (set version=%%x)
if "%version%"=="" (
    for /f "tokens=* usebackq" %%x in (`git rev-parse --short HEAD 2^>nul`) do (set version=%%x)
)
if "%version%"=="" set version=dev
if "%RELEASE_BUILD%"=="" (
    echo #define SAR_VERSION "%version%-canary">Version.hpp
    echo #define SAR_DEV_BUILD 1 >>Version.hpp
) else (
    echo #define SAR_VERSION "%version%">Version.hpp
)
echo #define SAR_DEMO_SIGN_PUBKEY { %DEMO_SIGN_PUBKEY% }>>Version.hpp
echo #define SAR_DEMO_SIGN_PRIVKEY { %DEMO_SIGN_PRIVKEY% }>>Version.hpp
