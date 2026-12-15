#pragma once
#include "efp_input.hpp"
#include "model.hpp"

namespace gjp {
bool is_communication_task(const efp_input::Input&);
Model load_communication(const efp_input::Input&);
}
