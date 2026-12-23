#pragma once

#include "Features/Feature.hpp"

class ObservationRoom : public Feature {
public:
	ObservationRoom();
	~ObservationRoom();

	static void OnEntityInput(const char *entName, const char *className, const char *inputName, const char *param);
};

extern ObservationRoom *observationRoom;
