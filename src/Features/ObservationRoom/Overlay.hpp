#pragma once

#include "Features/Hud/Hud.hpp"

class ObservationRoomHud : public Hud {
public:
	ObservationRoomHud();
	bool ShouldDraw() override;
	bool GetCurrentSize(int &xSize, int &ySize) override;
	void Paint(int slot) override;
};

extern ObservationRoomHud observationRoomHud;
