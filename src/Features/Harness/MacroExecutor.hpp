#pragma once
#include <grpcpp/grpcpp.h>

#include "harness.pb.h"

class MacroExecutor {
 public:
  explicit MacroExecutor(grpc::ServerContext* context) : context_(context) {}

  portal2_harness::MacroResult Execute(
      const portal2_harness::MacroRequest& req);

 private:
  grpc::ServerContext* context_;
};
