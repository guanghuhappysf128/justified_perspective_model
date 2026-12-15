#include "model.hpp"

#include <algorithm>
#include <chrono>
#include <fstream>
#include <iostream>
#include <stdexcept>

namespace {
using namespace gjp;

struct Scratch {
    std::filesystem::path path;
    Scratch() {
        const auto stamp = std::chrono::steady_clock::now().time_since_epoch().count();
        path = std::filesystem::temp_directory_path() / ("jpm-efp-test-" + std::to_string(stamp));
        if (!std::filesystem::create_directory(path)) throw std::runtime_error("Cannot create test directory");
    }
    ~Scratch() { std::error_code ignored; std::filesystem::remove_all(path, ignored); }
    Model load(const char* filename, const char* contents) const {
        auto p = path / filename;
        std::ofstream(p) << contents;
        return load_efp(p, false);
    }
};

void require(bool value, const std::string& message) {
    if (!value) throw std::runtime_error(message);
}
History apply(const Model& m, Engine& e, History h, const std::string& name) {
    auto a = std::find_if(m.actions.begin(), m.actions.end(), [&](const Action& x){ return x.name == name; });
    require(a != m.actions.end() && a->enabled(e,h), "Unexpectedly unavailable: " + name);
    return e.extend(h, a->apply(e,h).value());
}
std::vector<bool> goals(const Model& m, Engine& e, History h) {
    std::vector<bool> values;
    for (const auto& g : m.goals) values.push_back(e.holds(h,g));
    return values;
}

void collaboration(const Scratch& scratch) {
    auto m = scratch.load("cc.txt", R"(
        agent a,b; fluent here, p, q; action left, right, check_a, check_b, tell;
        executable left if -here; left causes here if -here; a observes left; b observes left;
        executable right if here; right causes -here if here; a observes right; b observes right;
        executable check_a if here; check_a determines q; a observes check_a;
        executable check_b if here; check_b determines p; b observes check_b;
        executable tell if B(a,p); tell announces p; a observes tell; b observes tell;
        initially -here,p,-q; initially C([a,b],-here);
        initially C([a,b],(p,-q)|(-p,q));
        goal B(a,-q); goal B(a,p); goal B(b,p);
        goal B(a,(-B(b,p),-B(b,-p))); goal C([a,b],p); goal B(b,B(a,here));
    )");
    require(m.current_world_sufficient, "Validated CC should admit exact endpoint duplicate checks");
    Engine e(m);
    auto start = apply(m,e,e.initial(),"left");
    auto known = apply(m,e,start,"check_a");
    require(goals(m,e,known) == std::vector<bool>{true,true,false,true,false,true},
            "Private sensing failed to infer a correlated fact or leaked its value");
    auto both = apply(m,e,known,"check_b");
    auto other = apply(m,e,apply(m,e,start,"check_b"),"check_a");
    other = apply(m,e,apply(m,e,other,"right"),"left");
    require(both != other && e.last(both) == e.last(other), "Fixture should converge from distinct histories");
    require(goals(m,e,both) == std::vector<bool>{true,true,true,true,false,true},
            "Separate private observations should leave second-order ignorance intact");
    for (const auto* action : {"right","tell","left"}) {
        require(goals(m,e,both) == goals(m,e,other), "Converging CC histories disagree on nested goals");
        both = apply(m,e,both,action);
        other = apply(m,e,other,action);
    }
    require(goals(m,e,both) == goals(m,e,other) &&
            goals(m,e,both) == std::vector<bool>{true,true,true,false,true,true},
            "Public announcement should give common belief after either history");
}

void communication(const Scratch& scratch) {
    auto m = scratch.load("communication.txt", R"(
        agent a,b,c; fluent here, q; action move, sense, shout_1, shout_2;
        executable move if -here; executable move if -here;
        move causes here; a observes move; b observes move;
        executable sense; sense determines q; a observes sense;
        executable shout_1 if B(a,q); shout_1 announces q;
        a observes shout_1; b observes shout_1 if here;
        executable shout_2 if B(a,q); shout_2 announces q; a observes shout_2; c observes shout_2;
        initially q,-here; initially C([a,b,c],-here);
        goal B(b,here); goal B(b,q); goal B(c,q); goal B(b,B(c,q));
        goal B(b,-B(c,q)); goal B(a,(B(c,q)|B(c,-q)));
    )");
    Engine e(m);
    auto h = apply(m,e,e.initial(),"sense");
    auto before_move = apply(m,e,h,"shout_1");
    require(goals(m,e,before_move)==std::vector<bool>{false,false,false,false,true,false},
            "Conditional listeners must satisfy the observer condition in the pre-state");
    h = apply(m,e,apply(m,e,before_move,"move"),"shout_1");
    require(goals(m,e,h)==std::vector<bool>{true,true,false,false,true,false},
            "Observers of movement track location and witnesses learn a static secret");
    h = apply(m,e,h,"shout_2");
    require(goals(m,e,h)==std::vector<bool>{true,true,true,false,true,true},
            "Separate truthful announcements should preserve the outsider's apparent ignorance");
}

void coin(const Scratch& scratch) {
    auto m = scratch.load("coin.txt", R"(
        agent a,b,c; fluent tail,looking_b; action peek,shout;
        executable peek; peek determines tail; a observes peek; b aware_of peek if looking_b;
        executable shout if B(a,tail),tail; shout announces tail;
        a observes shout; b observes shout if looking_b;
        initially tail,looking_b; initially C([a,b,c],looking_b);
        goal B(b,(-B(a,tail),-B(a,-tail))); goal B(c,(-B(a,tail),-B(a,-tail)));
        goal -B(b,(B(a,tail)|B(a,-tail))); goal B(b,tail); goal C([a,b],tail);
    )");
    require(!m.current_world_sufficient, "Coin needs observation histories for duplicate checks");
    Engine e(m);
    auto h = e.initial();
    require(goals(m,e,h) == std::vector<bool>{true,true,true,false,false}, "Initial Coin ignorance");
    h = apply(m,e,h,"peek");
    require(goals(m,e,h) == std::vector<bool>{false,true,false,false,false},
            "Partial witness should learn who knows the outcome without learning it");
    h = apply(m,e,h,"shout");
    require(goals(m,e,h) == std::vector<bool>{false,true,false,true,true}, "Common belief after shout");
}

void coin_summaries(const Scratch& scratch) {
    const auto input = scratch.path / "coin-summary.txt";
    std::ofstream source(input);
    source << R"(
        agent a,b,c; fluent tail,flag; action private_a, partial, joint, on, off;
        executable private_a; private_a determines tail; a observes private_a;
        executable partial; partial determines tail; b observes partial; a aware_of partial;
        executable joint; joint determines tail; b observes joint; c observes joint if flag; a aware_of joint;
        executable on if -flag; on causes flag; b observes on; c observes on;
        executable off if flag; off causes -flag; a observes off; c observes off;
        initially tail,-flag; initially C([a,b,c],-flag);
        goal ( -B(a,(B(c,tail)|B(c,-tail))) );
        goal B(b,(-B(a,tail),-B(a,-tail)));
        goal C([a,b,c],tail); goal C([a,b],tail); goal C([b,c],tail);
        goal B(a,C([b,c],tail)); goal B(a,B(c,flag));
    )";
    for (char i : std::string("abc")) for (char j : std::string("abc"))
        for (char k : std::string("abc"))
            source << "goal B(" << i << ",B(" << j << ",B(" << k << ",tail)));\n"
                   << "goal B(" << i << ",B(" << j << ",B(" << k << ",-flag)));\n";
    // NewMA asks whether a prefix believes that ignorance is common. Cover
    // both one-agent and multi-agent prefixes that intersect the common group.
    for (char who : std::string("abc")) {
        const std::string a(1, who);
        const std::string ignorant = "(-B(" + a + ",tail),-B(" + a + ",-tail))";
        source << "goal B(c,C([a,b,c]," << ignorant << "));\n"
               << "goal B(a,B(c,C([a,b]," << ignorant << ")));\n";
    }
    source.close();
    auto reference = load_efp(input, false), summary = load_efp(input);
    require(!reference.current_world_sufficient && summary.current_world_sufficient, "Coin duplicate-key modes");
    Engine original(reference), compact(summary);
    std::size_t histories = 0;
    auto compare = [&](auto& visit, History l, History r, unsigned depth) -> void {
        ++histories;
        for (std::size_t i = 0; i < reference.goals.size(); ++i) {
            if (original.evaluate(l, reference.goals[i]) != compact.evaluate(r, summary.goals[i]) ||
                original.holds(l, reference.goals[i]) != compact.holds(r, summary.goals[i]))
                throw std::runtime_error("Coin summary differs at depth " + std::to_string(depth)
                                         + " on " + reference.goal_names[i]);
        }
        if (depth == 5) return;
        for (std::size_t i = 0; i < reference.actions.size(); ++i) {
            const auto& a = reference.actions[i]; const auto& b = summary.actions[i];
            const bool allowed = a.enabled(original,l);
            require(a.name == b.name && allowed == b.enabled(compact,r), "Coin summary changed executability");
            if (allowed) visit(visit, original.extend(l,a.apply(original,l).value()),
                               compact.extend(r,b.apply(compact,r).value()), depth+1);
        }
    };
    compare(compare, original.initial(), compact.initial(), 0);
    require(histories > 1000, "insufficient differential Coin histories");
    std::ofstream(input, std::ios::app) << "goal C([a,b],-tail);\n";
    auto fallback = load_efp(input), history = load_efp(input, false);
    require(!fallback.current_world_sufficient, "Unsupported common goal must select history evaluation");
    Engine fe(fallback), he(history);
    auto fh = fe.initial(), hh = he.initial();
    for (const char* name : {"on", "joint", "partial", "off"}) {
        fh = apply(fallback, fe, fh, name);
        hh = apply(history, he, hh, name);
        require(goals(fallback, fe, fh) == goals(history, he, hh), "Coin fallback differs on replay");
    }
}
void public_establishment(const Scratch& files) {
    auto model = files.load("establish.txt", R"(
        agent a,b; fluent key,tails; action take,peek;
        executable take if -key; take causes key; a observes take; b observes take;
        executable peek if key; peek causes tails; a observes peek;
        initially -key,tails; initially C([a,b],-key);
        goal B(a,tails); goal B(b,tails); goal C([a,b],key);
        goal B(a,B(b,tails)); goal C([a,b],tails); goal C([a],tails);
    )");
    Engine engine(model);
    require(model.current_world_sufficient, "Monotone private events admit endpoint duplicate checks");
    require(goals(model,engine,engine.initial()) == std::vector<bool>{false,false,false,false,false,false},
            "Initially nobody knows the uncertain result");
    auto final = apply(model,engine,apply(model,engine,engine.initial(),"take"),"peek");
    require(goals(model,engine,final) == std::vector<bool>{true,false,true,false,false,true},
            "Only the witness learns the established private result");
    const auto repeated = apply(model,engine,final,"peek");
    require(engine.last(repeated) == engine.last(final) &&
                goals(model,engine,repeated) == goals(model,engine,final),
            "Repeating an established private effect preserves nested goals");
    auto newma = files.load("newma.txt", R"(
        agent a,b; fluent tail; action peek;
        executable peek; peek determines tail; a observes peek; b aware_of peek;
        initially tail; initially C([a,b],(-B(a,tail),-B(a,-tail)));
        initially C([a,b],(-B(b,-tail),-B(b,tail)));
        goal B(b,B(a,tail)|B(a,-tail)); goal B(b,tail);
    )");
    Engine knowledge(newma);
    require(goals(newma,knowledge,knowledge.initial()) == std::vector<bool>{false,false},
            "Explicit common ignorance starts without learned-whether flags");
    require(goals(newma,knowledge,apply(newma,knowledge,knowledge.initial(),"peek")) ==
                std::vector<bool>{true,false}, "Partial witness sees who learned");
}
} // namespace

int main() {
    try {
        Scratch files;
        public_establishment(files);
        collaboration(files);
        communication(files);
        coin(files);
        coin_summaries(files);
    } catch (const std::exception& e) {
        std::cerr << e.what() << '\n';
        return 1;
    }
}
