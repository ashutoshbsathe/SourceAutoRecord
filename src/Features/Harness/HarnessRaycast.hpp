#pragma once

#include "harness.pb.h"

bool ExecuteHarnessRaycast(float yaw, float pitch, bool ignoreTransparent,
                           portal2_harness::RaycastResponse* out);
