// No-op Renderer stubs used when SAR's FFmpeg video renderer (Renderer.cpp)
// is excluded from Harness and ObservationRoom builds.

#include "Features/Renderer.hpp"

namespace Renderer {
int segmentEndTick = -1;
bool isDemoLoading = false;
void Frame() {}
void Init(void **videomode) {}
void Cleanup() {}
bool IsRunning() { return false; }
void ReadScreenPixels(int, int, int, int, void *, ImageFormat) {}
}  // namespace Renderer
