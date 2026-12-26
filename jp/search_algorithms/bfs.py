from search import Search


# the search name should be the same as python file name
class bfs(Search):
    check_duplicates = False

    def __init__(self, handlers, search_name):
        super().__init__(handlers, search_name)
        # bfs updating
        self.h_weight = 0

    # the below are functions should not change to test different search algorithm
    # the changable are the self.h_weight and self.g_weight
    def _h(self,node,problem,p_path):
        h = self.heuristic(node,problem,p_path)
        return h
    
    def _f(self,h,g):
        f = g*self.g_weight+h*self.h_weight
        return f

    def _remaining_goal(self,h):
        self.goal_checked += 1
        return h

    class SearchNode(Search.SearchNode):
        zero_cost_ancestors = frozenset()

    def _successor(self, problem, parent, action):
        node, goals = super()._successor(problem, parent, action)
        if node is not None and action.cost == 0:
            key = self._state_key(parent)
            node.zero_cost_ancestors = parent.zero_cost_ancestors | {key}
        return node, goals

    def _duplication_check(self, node):
        # Tree search only cuts cycles within the current run of zero-cost edges.
        return not node.zero_cost_ancestors or self._state_key(node) not in node.zero_cost_ancestors

    def _unknown_check(self,succ_node,goal_dict):
        return True
        if succ_node.remaining_goal <= self.max_goal_num:
            return True
        else:
            return False
