import csv
import logging
import time
from contextlib import contextmanager

import psutil
from pddl_model import Problem

from util import setup_logger, PriorityQueue, make_hashable, parse_ep_query, parse_jp_query
from util import Entity, EntityType, Condition, ConditionType, Ternary, EPFType

LOGGER_LEVEL = logging.INFO
SPLIT_KEY_WORD = "@"


class SearchLimit(Exception):
    """Stop a search or replay without assigning a truth value to an unfinished query."""


class Search:
    group_check_on_generation = False
    group_check_duplicates = True

    def __init__(self, handlers, search_name):
        self.search_name = search_name
        self.logger = setup_logger(search_name, handlers, logger_level=LOGGER_LEVEL)
        self.heuristic = self.goal_counting
        self.h_weight = 1
        self.g_weight = 1
        self._reset()

    def _reset(self):
        self.expanded = 0
        self.goal_checked = 0
        self.generated = 1
        self.pruned = 0
        self.pruned_by_unknown = 0
        self.pruned_by_visited = 0
        self.visited = set()
        self.result = {}
        self.branch_factors = []
        self.filtered_branching_factors = []
        self.unknown_goal_name = []
        self.novelty_dict = {}
        self.sorted_goal_list = []
        self.max_goal_num = 0

    class SearchNode:
        def __init__(self,state,remaining_goal_num,perspective_dict,path):
            self.state = state
            self.perspective_dict = perspective_dict
            self.remaining_goal = remaining_goal_num
            self.path = path

    def _h(self, node, goal_dict, problem):
        return self.heuristic(node, goal_dict, problem)

    def _f(self,h,g):
        f = g*self.g_weight+h*self.h_weight
        return f

    def _remaining_goal(self,h):
        self.goal_checked += 1
        return h
    # def _isGoal(self,current_p, current_node):
    #     return (current_p - self._gn(current_node)*1) == 0

    def _gn(self,node):
        path = node.path
        return len(path)-1
    
    
    
    def _duplication_check(self, state, sgp_p_dict):
        tails = {name: history[-1] for name, history in sgp_p_dict.items()}
        key = (make_hashable(state), make_hashable(tails))
        if key in self.visited:
            return False
        self.visited.add(key)
        return True

    def _unknown_check(self,succ_node,goal_dict):
        
        for goal_name,goal_value in goal_dict.items():
            if goal_name in self.unknown_goal_name:
                if not goal_value:
                    return False
        return True
            

    def action_filter(self,problem,all_legal_action_name):
        return all_legal_action_name

    def _check_limits(self, force_memory_check=False):
        now = time.monotonic()
        if now >= self.deadline:
            raise SearchLimit("TIMEOUT")
        # Group projection loops can call this hook many times per node.
        if force_memory_check or now >= self.next_memory_check:
            if self.process.memory_info().rss > self.memoryout * 1024 * 1024:
                raise SearchLimit("MEMORYOUT")
            self.next_memory_check = now + 0.05

    def _collect_unknown_goals(self, problem):
        for key, goal in problem.goals.items():
            if goal.condition_type != ConditionType.EP or goal.condition_formula.epf_type != EPFType.EP:
                continue
            if goal.target_value == Ternary.UNKNOWN:
                self.unknown_goal_name.append(key)
                continue
            positive = True
            for sign, _, _ in parse_ep_query(goal.condition_formula.ep_query):
                if sign == "!":
                    positive = not positive
                elif sign == "$" and positive:
                    self.unknown_goal_name.append(key)
                    break

    @contextmanager
    def _bounded_run(self, problem, time_out, memory_out):
        self._reset()
        problem.reset_statistics()
        self.memoryout = memory_out * 1024
        self.deadline = time.monotonic() + time_out
        self.next_memory_check = 0
        self.process = psutil.Process()
        self.result.update(timeout=time_out, memoryout=self.memoryout, plan=[])
        self.max_goal_num = len(problem.goals)
        self.sorted_goal_list = list(problem.goals)
        self._collect_unknown_goals(problem)

        model = problem.epistemic_model
        model.common_stats = dict.fromkeys(model.common_stats, 0)
        previous_check = model.check_limits
        model.check_limits = self._check_limits
        try:
            yield
            self._check_limits(force_memory_check=True)
        except SearchLimit as limit:
            self.result.update(running=str(limit), plan=[])
        finally:
            model.check_limits = previous_check

        self.result["solvable"] = self.result["running"] == "SUCC"
        self.result["path_length"] = len(self.result["plan"])
        self._finalise_result(problem)

    def searching(self, problem: Problem, time_out: int, memory_out: int, max_depth=None):
        if max_depth is not None and max_depth < 0:
            raise ValueError("max_depth must be nonnegative")
        with self._bounded_run(problem, time_out, memory_out):
            self.result["max_depth"] = max_depth
            self._check_limits()
            self.result["running"] = self._search(problem, max_depth)
        return self.result

    def _search(self, problem, max_depth):
        path = [(problem.initial_state, "")]
        remaining, goals, perspectives = problem.is_goal(path)
        self.goal_checked += 1
        root = self.SearchNode(problem.initial_state, remaining, perspectives, path)
        frontier = PriorityQueue()
        frontier.push(root, self._f(self._h(root, goals, problem), self._gn(root)))
        depth_limited = False

        while not frontier.isEmpty():
            self._check_limits()
            node = frontier.pop()
            if node.remaining_goal == 0:
                self.result["plan"] = [name for _, name in node.path[1:]]
                self.logger.info("Goal found. Plan is %s", self.result["plan"])
                return "SUCC"
            if max_depth is not None and len(node.path) - 1 >= max_depth:
                depth_limited = True
                continue

            actions, perspectives = problem.get_all_legal_actions(
                node.state, node.path, node.perspective_dict
            )
            if not problem.has_group_queries and not self._duplication_check(node.state, perspectives):
                self.pruned_by_visited += 1
                continue

            self.expanded += 1
            self.branch_factors.append(len(actions))
            # Histories agree iff their prefixes and their last worlds agree.
            # The root is unique. Expanding each prefix once and merging equal
            # siblings thus deduplicates complete state histories by induction.
            # Actions have no separate observation beyond their state effects.
            merge = problem.has_group_queries and self.group_check_duplicates
            siblings = set() if merge else None
            for name in sorted(actions):
                self._check_limits()
                state = problem.generate_successor(node.state, actions[name], node.path)
                if state is None:
                    continue
                if siblings is not None:
                    world = make_hashable(state)
                    if world in siblings:
                        self.pruned_by_visited += 1
                        continue
                    siblings.add(world)
                path = node.path + [(state, name)]
                remaining, goals, perspectives = problem.is_goal(path)
                self.goal_checked += 1
                successor = self.SearchNode(state, remaining, perspectives, path)
                # A group goal can regain UNKNOWN after an intermediate step.
                if not problem.has_group_queries and not self._unknown_check(successor, goals):
                    self.pruned_by_unknown += 1
                    continue
                self.generated += 1
                # Unit-cost FIFO BFS generates all shorter paths first.
                if problem.has_group_queries and self.group_check_on_generation and remaining == 0:
                    self.result["plan"] = [action for _, action in path[1:]]
                    return "SUCC"
                priority = self._f(self._h(successor, goals, problem), self._gn(successor))
                frontier.push(successor, priority)

        return "DEPTH_LIMIT" if depth_limited else "UNSOLVED"

    def validating(self, plan, problem: Problem, time_out: int, memory_out: int,
                   save_belief: str = None, schemas=None):
        """Replay every action, then test the final state, without search pruning."""
        with self._bounded_run(problem, time_out, memory_out):
            self._check_limits()
            self.result["running"] = self._replay(list(plan), problem, save_belief, schemas)
        status = self.result["running"]
        self.result["valid"] = (status == "SUCC") if status in ("SUCC", "INVALID") else None
        return self.result

    def _replay(self, plan, problem, save_belief, schemas):
        state = problem.initial_state
        path = [(state, "")]
        for step, name in enumerate(plan, start=1):
            self._check_limits()
            actions, _ = problem.get_all_legal_actions(state, path, {})
            self.expanded += 1
            self.branch_factors.append(len(actions))
            if name not in actions:
                self.result.update(failed_step=step, reason=f"Illegal action {name!r}")
                return "INVALID"
            state = problem.generate_successor(state, actions[name], path)
            if state is None:
                self.result.update(failed_step=step, reason=f"No legal successor for {name!r}")
                return "INVALID"
            self.generated += 1
            path.append((state, name))

        self._check_limits()
        model = problem.epistemic_model
        previous_results = model.ep_results
        model.ep_results = {}
        try:
            remaining, goals, perspectives = problem.is_goal(path)
            self.result["goal_values"] = {key: value.name for key, value in model.ep_results.items()}
        finally:
            model.ep_results = previous_results
        self.result["goal_results"] = goals
        self.goal_checked += 1
        if save_belief:
            # Include named precondition perspectives as well as goal perspectives.
            _, perspectives = problem.get_all_legal_actions(state, path, perspectives)
            self._save_beliefs(perspectives, save_belief, schemas)
        if remaining:
            self.result["reason"] = "The final state does not satisfy all goals"
            return "INVALID"
        self.result["plan"] = plan
        return "SUCC"

    def _save_beliefs(self, perspectives, filename, schemas):
        histories = {key: value for key, value in perspectives.items() if "o [" not in key}
        variables = sorted({
            name
            for history in histories.values()
            for world in history
            for name in world
            if not schemas or any(schema in name for schema in schemas)
        })
        with open(filename, "w", newline="") as output:
            writer = csv.DictWriter(output, fieldnames=["Belief Key", "World Index", *variables])
            writer.writeheader()
            for key, history in histories.items():
                for index, world in enumerate(history):
                    row = {"Belief Key": key, "World Index": index}
                    for name in variables:
                        value = world.get(name, "")
                        row[name] = getattr(value, "name", value)
                    writer.writerow(row)

    def _finalise_result(self,problem:Problem):
        # logger output
        ontic_goal_list = list()
        epistemic_goal_list = list()
        for key,item in problem.goals.items():
            condition : Condition = item
            if condition.condition_type == ConditionType.ONTIC:
                ontic_goal_list.append(key)
            elif condition.condition_type == ConditionType.EP:
                epistemic_goal_list.append(key)
            else:
                raise ValueError("Unknown condition type")
        self.pruned = self.pruned_by_unknown + self.pruned_by_visited
        
        
        self.logger.info(f'[number of node pruned_by_unknown]: {self.pruned_by_unknown}')
        self.logger.info(f'[number of node pruned_by_visited]: {self.pruned_by_visited}')
        self.logger.info(f'[number of node pruned]: {self.pruned}')
        self.logger.info(f'[number of node goal_checked]: {self.goal_checked}')
        self.logger.info(f'[number of node expansion]: {self.expanded}')
        self.logger.info(f'[number of node generated]: {self.generated}')
        self.logger.info(f'[number of epistemic formulas evaluation: {problem.epistemic_calls}]')
        self.logger.info(f'[time in epistemic formulas evaluation: {problem.epistemic_call_time}]')
        self.logger.info(f'[avg time in epistemic formulas evaluation: {0 if problem.epistemic_calls == 0 else problem.epistemic_call_time.total_seconds()*1000/problem.epistemic_calls}]')
        self.logger.info(f'[total_goal_size: {len(ontic_goal_list)+len(epistemic_goal_list)}]')
        self.logger.info(f'[ontic_goal_size: {len(ontic_goal_list)}]')
        self.logger.info(f'[epistemic_goal_size: {len(epistemic_goal_list)}]')
        self.logger.info(f'[ontic_goals: {ontic_goal_list}]')
        self.logger.info(f'[epistemic_goals: {epistemic_goal_list}]')
        self.logger.info(f'[goals: {ontic_goal_list+epistemic_goal_list}]')
        self.logger.info(f'[epistemic_call_time_max: {problem.epistemic_call_time_max.total_seconds()*1000}]')
        self.logger.info(f'[functions: {len(list(problem.functions.keys()))}]')
        # file output
        self.result.update({'pruned':self.pruned})
        self.result.update({'pruned_by_unknown':self.pruned_by_unknown})
        self.result.update({'pruned_by_visited':self.pruned_by_visited})
        self.result.update({'goal_checked':self.goal_checked})
        self.result.update({'expanded':self.expanded})
        self.result.update({'generated':self.generated})
        self.result.update({'epistemic_calls':problem.epistemic_calls})
        self.result.update({'epistemic_call_time':problem.epistemic_call_time.total_seconds()})
        self.result.update({'epistemic_call_time_avg':0 if problem.epistemic_calls == 0 else problem.epistemic_call_time.total_seconds()*1000/problem.epistemic_calls})
        self.result.update({'epistemic_call_time_max':problem.epistemic_call_time_max.total_seconds()*1000})
        self.result.update({'epistemic_call_length':problem.epistemic_call_length})
        self.result.update({'epistemic_call_length_avg':0 if problem.epistemic_calls == 0 else problem.epistemic_call_length/problem.epistemic_calls})
        self.result.update({'epistemic_call_length_max':problem.epistemic_call_length_max})
        self.result.update({'total_goal_size':len(ontic_goal_list)+len(epistemic_goal_list)})
        self.result.update({'ontic_goal_size':len(ontic_goal_list)})
        self.result.update({'epistemic_goal_size':len(epistemic_goal_list)})
        self.result.update({'ontic_goals':ontic_goal_list})
        self.result.update({'epistemic_goals':epistemic_goal_list})
        self.result.update({'goals':ontic_goal_list+epistemic_goal_list})
        self.result.update({'functions':len(list(problem.functions.keys()))})
        self.result.update({'domain_path':problem.domain_path})
        self.result.update({'problem_path':problem.problem_path})

        max_depth = 0
        goal_agents = set()
        for key in epistemic_goal_list:
            formula = problem.goals[key].condition_formula
            parse = parse_ep_query if formula.epf_type == EPFType.EP else parse_jp_query
            layers = parse(formula.ep_query)
            max_depth = max(max_depth, len(layers))
            for _, _, members in layers:
                goal_agents.update(members)
        self.result.update(
            max_goal_depth=max_depth, num_of_unknown_goals=len(self.unknown_goal_name),
            num_of_goal_agents=len(goal_agents), goal_agents=sorted(goal_agents),
        )

        agents= set()
        for k,item in problem.entities.items():
            entity : Entity = item
            if entity.entity_type == EntityType.AGENT:
                agents.add(k)
        self.result.update({'agents': sorted(agents)})
        self.result.update({'num_of_agents':len(agents)})
        
        ## added for common perspective iterations
        stats = problem.epistemic_model.common_stats
        calls = stats["calls"]
        self.result.update(
            common_calls=calls,
            common_computations=stats["computations"],
            common_total=stats["rounds_total"],
            common_max=stats["rounds_max"],
            common_average=stats["rounds_total"] / calls if calls else 0,
            common_size_total=stats["size_total"],
            common_size_max=stats["size_max"],
            common_size_average=stats["size_total"] / calls if calls else 0,
        )

        avg_branching_factors = 0
        max_branching_factors = 0
        avg_filtered_branching_factors = 0
        max_filtered_branching_factors = 0
        if not self.branch_factors == list():
            avg_branching_factors = sum(self.branch_factors)/len(self.branch_factors)
            max_branching_factors = max(self.branch_factors)
        if not self.filtered_branching_factors == list():
            avg_filtered_branching_factors = sum(self.filtered_branching_factors)/len(self.filtered_branching_factors)
            max_filtered_branching_factors = max(self.filtered_branching_factors)
        self.logger.info(f'[number of averaged unfiltered branching factors]: {avg_branching_factors}')
        self.logger.info(f'[number of max unfiltered branching factors]: {max_branching_factors}')
        # self.logger.info(f'[number of average filtered branching factors]: {avg_filtered_branching_factors}')
        # self.logger.info(f'[number of max filtered branching factors]: {max_filtered_branching_factors}')
        self.result.update({'avg_branching_factors': avg_branching_factors})
        self.result.update({'max_branching_factors': max_branching_factors})
        # self.result.update({'avg_filtered_branching_factors': avg_filtered_branching_factors})
        # self.result.update({'max_filtered_branching_factors': max_filtered_branching_factors})        



    def group_epistemic_goals(self,problem):
        group_eg_dict = {}
        for eq_str,value in problem.goals.epistemic_dict.items():
            var_str = eq_str.split(" ")[-1].split(",")[0][2:-1]
            if var_str in group_eg_dict:
                group_eg_dict[var_str].append((eq_str,value))
            else:
                group_eg_dict.update({var_str:[(eq_str,value)]})
        return group_eg_dict





    # it is not admissible
    def goal_counting(self,node,goal_dict,problem):
        # print(problem.problem_path)


            
        remain_goal_number = list(goal_dict.values()).count(False)
        # state = node.state
        
        # # customised a maze distance for blocked grid problem
        # if "BlockCells" in problem.problem_path:
        #     # this is customised for the blocked grid problem
        #     # this can be done by using algorithm to find the maze distance
        #     # maze_distance = {
        #     #     'r1':2,'r2':1,'r3':0,'r4':3,'r7':4,'r8':5,'r9':6,
        #     #     'r10':5,'r11':6,'r12':7
        #     # }
        #     all_maze_distance = {
        #         ('r1','r1'):0, ('r1','r2'):1, ('r1','r3'):2, 
        #         ('r1','r4'):1, ('r1','r5'):99, ('r1','r6'):99,
        #         ('r1','r7'):2, ('r1','r8'):3, ('r1','r9'):4,
        #         ('r1','r10'):3, ('r1','r11'):4, ('r1','r12'):5,
        #         ('r2','r1'):1, ('r2','r2'):0, ('r2','r3'):1,
        #         ('r2','r4'):2, ('r2','r5'):99, ('r2','r6'):99,
        #         ('r2','r7'):3, ('r2','r8'):4, ('r2','r9'):5,
        #         ('r2','r10'):4, ('r2','r11'):5, ('r2','r12'):6,
        #         ('r3','r1'):2, ('r3','r2'):1, ('r3','r3'):0,
        #         ('r3','r4'):3, ('r3','r5'):99, ('r3','r6'):99,
        #         ('r3','r7'):4, ('r3','r8'):5, ('r3','r9'):6,
        #         ('r3','r10'):5, ('r3','r11'):6, ('r3','r12'):7,
        #         ('r4','r1'):1, ('r4','r2'):2, ('r4','r3'):3,
        #         ('r4','r4'):0, ('r4','r5'):99, ('r4','r6'):99,
        #         ('r4','r7'):1, ('r4','r8'):2, ('r4','r9'):3,
        #         ('r4','r10'):2, ('r4','r11'):3, ('r4','r12'):4,
        #         ('r5','r1'):99, ('r5','r2'):99, ('r5','r3'):99,
        #         ('r5','r4'):99, ('r5','r5'):99, ('r5','r6'):99,
        #         ('r5','r7'):99, ('r5','r8'):99, ('r5','r9'):99,
        #         ('r5','r10'):99, ('r5','r11'):99, ('r5','r12'):99,
        #         ('r6','r1'):99, ('r6','r2'):99, ('r6','r3'):99,
        #         ('r6','r4'):99, ('r6','r5'):99, ('r6','r6'):99,
        #         ('r6','r7'):99, ('r6','r8'):99, ('r6','r9'):99,
        #         ('r6','r10'):99, ('r6','r11'):99, ('r6','r12'):99,
        #         ('r7','r1'):2, ('r7','r2'):3, ('r7','r3'):4,
        #         ('r7','r4'):1, ('r7','r5'):99, ('r7','r6'):99,
        #         ('r7','r7'):0, ('r7','r8'):1, ('r7','r9'):2,
        #         ('r7','r10'):1, ('r7','r11'):2, ('r7','r12'):3,
        #         ('r8','r1'):3, ('r8','r2'):4, ('r8','r3'):5,
        #         ('r8','r4'):2, ('r8','r5'):99, ('r8','r6'):99,
        #         ('r8','r7'):1, ('r8','r8'):0, ('r8','r9'):1,
        #         ('r8','r10'):2, ('r8','r11'):1, ('r8','r12'):2,
        #         ('r9','r1'):4, ('r9','r2'):5, ('r9','r3'):6,
        #         ('r9','r4'):3, ('r9','r5'):99, ('r9','r6'):99,
        #         ('r9','r7'):2, ('r9','r8'):1, ('r9','r9'):0,
        #         ('r9','r10'):3, ('r9','r11'):2, ('r9','r12'):1,
        #         ('r10','r1'):3, ('r10','r2'):4, ('r10','r3'):5,
        #         ('r10','r4'):2, ('r10','r5'):99, ('r10','r6'):99,
        #         ('r10','r7'):1, ('r10','r8'):2, ('r10','r9'):3,
        #         ('r10','r10'):0, ('r10','r11'):1, ('r10','r12'):2,
        #         ('r11','r1'):4, ('r11','r2'):5, ('r11','r3'):6,
        #         ('r11','r4'):3, ('r11','r5'):99, ('r11','r6'):99,
        #         ('r11','r7'):2, ('r11','r8'):1, ('r11','r9'):2,
        #         ('r11','r10'):1, ('r11','r11'):0, ('r11','r12'):1,
        #         ('r12','r1'):5, ('r12','r2'):6, ('r12','r3'):7,
        #         ('r12','r4'):4, ('r12','r5'):99, ('r12','r6'):99,
        #         ('r12','r7'):3, ('r12','r8'):2, ('r12','r9'):1,
        #         ('r12','r10'):2, ('r12','r11'):1, ('r12','r12'):0
        #     }
        #     for key,value in goal_dict.items():
        #         if not value and "agent_loc" in key:
        #             variable_name = problem.goals[key].condition_variable
        #             target_loc = problem.goals[key].target_value 
        #             current_loc = state[variable_name]
        #             # if not "agent_loc c" in key:
        #             #     # maze_distance_c = {
        #             #     #     'r1':2,'r2':1,'r3':0,'r4':3,'r7':3,'r8':3,'r9':3,
        #             #     #     'r10':3,'r11':3,'r12':3
        #             #     # }
        #             #     # remain_goal_number += maze_distance[current_loc] -1
        #             # # else:
        #             # # print(variable_name)
        #             # # print(current_loc)
        #             #     remain_goal_number += all_maze_distance[(current_loc,target_loc)]-1
        #             remain_goal_number += all_maze_distance[(current_loc,target_loc)]-1
        # elif "grid" in problem.problem_path:
        #     # this is customised for the unblocked grid problem
        #     # this can be done by using algorithm to find the maze distance
        #     maze_distance = {
        #         'r1':2,'r2':1,'r3':0,
        #         'r4':3,'r5':2,'r6':1,
        #         'r7':4,'r8':3,'r9':2,
        #         'r10':5,'r11':4,'r12':3
        #     }
        #     for key,value in goal_dict.items():
        #         if not value and "agent_loc" in key:
        #             variable_name = problem.goals[key].condition_variable   
        #             current_loc = state[variable_name]
        #             remain_goal_number += maze_distance[current_loc] -1
        return remain_goal_number
        heuristic_value = remain_goal_number
        
        # landmark_constrain = []
        temp_v_name_list = []
        for v_name, ep_goals in self.group_eg_dict.items():
            for ep_str,value in ep_goals:
                if not goal_dict[f"{ep_str} {value}"]:
                    temp_v_name_list.append(v_name)
                    # heuristic_value +=1
                    break

        temp_landmark = set()
                
        for temp_v_name in temp_v_name_list:
            # flag = True
            for temp_state in self.landmarks_dict[temp_v_name]:
                if not str(sorted(temp_state)) in temp_landmark:
                    temp_flag = True
                    for key,value in temp_state.items():
                        if key in state.keys():
                            if not state[key]==value:
                                temp_flag = False
                                break
                    if temp_flag:
                        heuristic_value +=1
                        temp_landmark.add(str(sorted(temp_state)))
                        break


        return heuristic_value,epistemic_dict

    def iw_gc(self,node,goal_dict,problem):
        
        # remain_goal_number = list(goal_dict.values()).count(False)
        novelty_str = ""
        for goal_key in self.sorted_goal_list:
            if goal_dict[goal_key]:
                novelty_str += "1"
            else:
                novelty_str += "0"
        if not novelty_str in self.novelty_dict:
            self.novelty_dict.update({novelty_str:dict()})
        novelty_items = state_to_dictkeys(node.state)
        for item in novelty_items:
            if not item in self.novelty_dict[novelty_str].keys():
                self.novelty_dict[novelty_str].update({item:1})
            else:
                self.novelty_dict[novelty_str][item] +=1
        h_value = max(self.novelty_dict[novelty_str].values())
        return h_value


def state_to_string(dicts):
    output = []
    for key,value in dicts.items():
        output.append(f'{key}:{value}')
    output.sort() 
    return str(output)

def state_to_dictkeys(state):
    output = []
    for key,value in state.items():
        novelty_key = key+ SPLIT_KEY_WORD + str(value)
        output.append(novelty_key)
    return output