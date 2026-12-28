#pragma once

#include "jpm/task.hpp"

bool fpddl_requires_groups(const std::string& domain, const std::string& problem);
Task load_individual_fpddl(const std::string& domain, const std::string& problem);
