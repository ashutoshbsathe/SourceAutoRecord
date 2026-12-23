#include "ObservationRoom.hpp"

ObservationRoom *observationRoom = nullptr;

ObservationRoom::ObservationRoom() {
	this->hasLoaded = true;
}

ObservationRoom::~ObservationRoom() {
	this->hasLoaded = false;
}

void ObservationRoom::OnEntityInput(const char *entName, const char *className, const char *inputName, const char *param) {
	(void)entName;
	(void)className;
	(void)inputName;
	(void)param;
}
