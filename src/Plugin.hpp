#pragma once
#include "Utils.hpp"

#ifdef OC_BUILD_OBSERVATION_ROOM
#	define SAR_PLUGIN_SIGNATURE "ObservationRoom v" SAR_VERSION
#else
#	define SAR_PLUGIN_SIGNATURE "SourceAutoRecord v" SAR_VERSION
#endif

// CServerPlugin
#define CServerPlugin_m_Size 16
#define CServerPlugin_m_Plugins 4

class Plugin {
public:
	CPlugin *ptr;
	int index;

public:
	Plugin();
};
