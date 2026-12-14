#include "MacroExecutor.hpp"

#include "Features/Tas/TasPlayer.hpp"
#include "Harness.hpp"
#include "Macros/Context.hpp"

portal2_harness::MacroResult MacroExecutor::Execute(
    const portal2_harness::MacroRequest& req) {
  using namespace macros;

  ExecCtx ctx{context_, 0};
  if (!harness || !harness->harnessControlActive || !tasPlayer ||
      !tasPlayer->IsActive()) {
    return ctx.Make(false, p2h::CANCELLED, "harness control not active");
  }

  switch (req.cmd_case()) {
    case p2h::MacroRequest::kGoto:
      return HandleGoTo(ctx, req.goto_());
    case p2h::MacroRequest::kMove:
      return HandleMove(ctx, req.move());
    case p2h::MacroRequest::kLook:
      return HandleLook(ctx, req.look());
    case p2h::MacroRequest::kWait:
      return HandleWait(ctx, req.wait());
    case p2h::MacroRequest::kUse:
      return HandleUse(ctx, req.use());
    case p2h::MacroRequest::kPlace:
      return HandlePlace(ctx, req.place());
    case p2h::MacroRequest::kShoot:
      return HandleShoot(ctx, req.shoot());
    case p2h::MacroRequest::kTraverse:
      return HandleTraverse(ctx, req.traverse());
    case p2h::MacroRequest::CMD_NOT_SET:
      break;
  }
  return ctx.Make(false, p2h::CANCELLED, "empty macro request");
}
