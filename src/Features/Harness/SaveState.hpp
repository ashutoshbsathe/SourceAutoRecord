#pragma once

#include <grpcpp/grpcpp.h>

#include "harness.pb.h"

class Portal2HarnessImpl;

namespace HarnessSave {

grpc::Status SaveState(Portal2HarnessImpl* impl, grpc::ServerContext* context,
                       const portal2_harness::SaveRequest* request,
                       portal2_harness::SaveResponse* response);

grpc::Status LoadState(Portal2HarnessImpl* impl, grpc::ServerContext* context,
                       const portal2_harness::LoadRequest* request,
                       portal2_harness::LoadResponse* response);

}  // namespace HarnessSave
