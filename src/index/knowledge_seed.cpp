#include "index/knowledge_seed.h"

#include <spdlog/spdlog.h>

namespace wizard::index {

static bool isSeeded(KnowledgeBase& kb) {
    auto results = kb.searchKnowledge("SOLID", "design_patterns", 1);
    return !results.empty();
}

// Helper: construct DomainKnowledge with id=0
static KnowledgeBase::DomainKnowledge DK(
    std::string domain, std::string topic, std::string content,
    std::string source, std::string tags) {
    KnowledgeBase::DomainKnowledge d;
    d.domain = std::move(domain);
    d.topic = std::move(topic);
    d.content = std::move(content);
    d.source = std::move(source);
    d.tags = std::move(tags);
    return d;
}

void seedKnowledgeBase(KnowledgeBase& kb) {
    if (!kb.isOpen()) return;
    if (isSeeded(kb)) return;

    spdlog::info("Seeding knowledge base with foundational software engineering knowledge...");

    // -- Design Patterns --

    kb.saveDomainKnowledge(DK("design_patterns", "SOLID Principles",
        "S - Single Responsibility: A class should have one reason to change.\n"
        "O - Open/Closed: Open for extension, closed for modification.\n"
        "L - Liskov Substitution: Subtypes must be substitutable for base types.\n"
        "I - Interface Segregation: Many specific interfaces > one general interface.\n"
        "D - Dependency Inversion: Depend on abstractions, not concretions.\n\n"
        "Application: When designing new classes, check each principle. If a class has multiple "
        "responsibilities, split it. If changing behavior requires modifying existing code, "
        "use strategy/template method pattern instead.",
        "Clean Architecture (Robert C. Martin)", "solid,oop,principles,architecture"));

    kb.saveDomainKnowledge(DK("design_patterns", "Creational Patterns",
        "Factory Method: Define interface for creating objects, let subclasses decide which class. "
        "Use when: exact type isn't known until runtime.\n"
        "Abstract Factory: Create families of related objects without specifying concrete classes.\n"
        "Builder: Construct complex objects step by step. Use when: constructor has >4 params.\n"
        "Singleton: Ensure a class has one instance. CAUTION: Often an anti-pattern. Prefer DI.\n"
        "Prototype: Clone existing objects. Use in C++ with virtual clone() method.",
        "Design Patterns (GoF, 1994)", "factory,builder,singleton,prototype,creational"));

    kb.saveDomainKnowledge(DK("design_patterns", "Structural Patterns",
        "Adapter: Convert interface of a class into another interface clients expect.\n"
        "Bridge: Separate abstraction from implementation (two class hierarchies).\n"
        "Composite: Treat individual objects and compositions uniformly (tree structures).\n"
        "Decorator: Attach additional responsibilities dynamically (wrapping).\n"
        "Facade: Provide simplified interface to complex subsystem.\n"
        "Proxy: Provide a surrogate or placeholder for another object.\n\n"
        "Modern C++ tip: Use std::variant + std::visit instead of classic Visitor pattern. "
        "Use CRTP (Curiously Recurring Template Pattern) for static polymorphism.",
        "Design Patterns (GoF) + Modern C++ Design (Alexandrescu)",
        "adapter,decorator,facade,proxy,composite,structural"));

    kb.saveDomainKnowledge(DK("design_patterns", "Behavioral Patterns",
        "Strategy: Define family of algorithms, make them interchangeable. "
        "In C++: use std::function or templates instead of class hierarchies.\n"
        "Observer: Define one-to-many dependency, notify on state change.\n"
        "Command: Encapsulate a request as an object. Enables undo/redo.\n"
        "State: Allow object to alter behavior when internal state changes.\n"
        "Template Method: Define skeleton in base class, defer steps to subclasses.\n"
        "Iterator: Provide sequential access without exposing representation.\n"
        "Chain of Responsibility: Pass request along a chain of handlers.\n\n"
        "Modern C++: std::function replaces most Strategy/Command patterns. "
        "Ranges replace most Iterator patterns. Coroutines replace some State machines.",
        "Design Patterns (GoF)", "strategy,observer,command,state,behavioral"));

    // -- Clean Code --

    kb.saveDomainKnowledge(DK("software_craft", "Clean Code Rules",
        "1. Functions should do ONE thing, do it well, do it only.\n"
        "2. Functions should be small - rarely over 20 lines.\n"
        "3. No more than 3 function parameters. Use objects for more.\n"
        "4. Don't return null - use Optional/expected/variant.\n"
        "5. Prefer exceptions to error codes in C++.\n"
        "6. Comments should explain WHY, not WHAT. Code should explain what.\n"
        "7. The Boy Scout Rule: Leave the code cleaner than you found it.\n"
        "8. DRY (Don't Repeat Yourself) but don't over-abstract.\n"
        "9. YAGNI (You Aren't Gonna Need It) - don't add features 'just in case'.\n"
        "10. Names should reveal intent. searchUser not su. isEligible not flag.",
        "Clean Code (Robert C. Martin, 2008)", "clean,naming,functions,readability"));

    kb.saveDomainKnowledge(DK("software_craft", "Refactoring Patterns",
        "Extract Method: Long method -> split into named helper functions.\n"
        "Inline Method: Trivial delegation -> remove indirection.\n"
        "Replace Temp with Query: Local variable -> method call.\n"
        "Replace Conditional with Polymorphism: Switch on type -> virtual dispatch.\n"
        "Introduce Parameter Object: Group of params -> struct/class.\n"
        "Replace Magic Number with Named Constant.\n"
        "Replace Inheritance with Delegation: IS-A -> HAS-A when inheritance doesn't fit.\n\n"
        "When to refactor: Rule of Three - first time just do it, second time wince, "
        "third time refactor. Before adding a feature, refactor to make it easy.",
        "Refactoring (Martin Fowler, 2018)", "refactoring,extract,inline,simplify"));

    // -- C++ --

    kb.saveDomainKnowledge(DK("cpp", "Modern C++ Best Practices (C++17/20/23)",
        "1. Use auto for complex types, explicit types for interfaces.\n"
        "2. Use smart pointers: unique_ptr (default), shared_ptr (shared ownership), never raw new.\n"
        "3. Use std::string_view for non-owning string references.\n"
        "4. Use std::span for non-owning contiguous sequences.\n"
        "5. Use std::expected<T,E> (C++23) or std::optional for error handling.\n"
        "6. Use structured bindings: auto [key, value] = pair;\n"
        "7. Use constexpr for compile-time computation.\n"
        "8. Use concepts (C++20) to constrain templates.\n"
        "9. Use ranges and views for lazy sequence transformations.\n"
        "10. Use std::format instead of printf/iostream formatting.\n"
        "11. Use enum class, not plain enum.\n"
        "12. Rule of Zero: If you don't manage resources, don't write special members.\n"
        "13. Rule of Five: If you write one of destructor/copy/move, write all five.\n"
        "14. Prefer composition over inheritance.\n"
        "15. RAII: Every resource acquisition is initialization.",
        "Effective Modern C++ (Scott Meyers) + C++ Core Guidelines",
        "cpp,modern,smart_ptr,raii,concepts,ranges"));

    kb.saveDomainKnowledge(DK("cpp", "C++ Performance and Optimization",
        "1. Measure before optimizing - use profiler (perf, VTune, Instruments).\n"
        "2. Cache locality matters more than algorithmic constant factors for N < 10000.\n"
        "3. std::vector is almost always faster than std::list (cache lines).\n"
        "4. Move semantics eliminate unnecessary copies - use std::move for rvalues.\n"
        "5. Small Buffer Optimization (SBO): std::string, std::function avoid heap for small data.\n"
        "6. Reserve containers when size is known: vec.reserve(n).\n"
        "7. Avoid virtual function calls in hot loops - use CRTP or std::variant.\n"
        "8. Use constexpr to move computation to compile time.\n"
        "9. Prefer stack allocation over heap.\n"
        "10. Branch prediction: put likely path first in if/else.\n"
        "11. Avoid false sharing in multi-threaded code (alignas(64) for thread-local data).\n"
        "12. Use sanitizers: -fsanitize=address,undefined,thread to catch bugs early.",
        "C++ High Performance (Andrist and Sehr) + Game Programming Patterns",
        "cpp,performance,cache,move,optimization"));

    // -- Python --

    kb.saveDomainKnowledge(DK("python", "Pythonic Patterns",
        "1. Use list/dict/set comprehensions over map/filter.\n"
        "2. Use generators for large sequences (yield, generator expressions).\n"
        "3. Use context managers (with statement) for resource cleanup.\n"
        "4. Use dataclasses or attrs instead of plain __init__.\n"
        "5. Use type hints everywhere (PEP 484) - enables tooling and documentation.\n"
        "6. Use pathlib.Path instead of os.path.\n"
        "7. Use f-strings for formatting.\n"
        "8. Use enum.Enum for named constants.\n"
        "9. EAFP > LBYL (Easier to Ask Forgiveness than Permission).\n"
        "10. Use Protocol (typing) for structural subtyping instead of ABC.\n"
        "11. Use __slots__ for memory-efficient data classes.\n"
        "12. Use functools.lru_cache for memoization.",
        "Fluent Python (Luciano Ramalho) + Effective Python (Brett Slatkin)",
        "python,pythonic,generators,comprehensions,typing"));

    // -- Algorithms --

    kb.saveDomainKnowledge(DK("algorithms", "Complexity Cheat Sheet",
        "Array: access O(1), search O(n), insert O(n), append O(1) amortized.\n"
        "Hash map: access O(1) avg, search O(1) avg, insert O(1) avg. Worst: O(n).\n"
        "BST (balanced): access O(log n), search O(log n), insert O(log n).\n"
        "Heap: find-min O(1), insert O(log n), extract-min O(log n).\n"
        "Sorting: comparison-based lower bound O(n log n). Radix sort O(nk).\n"
        "Graph BFS/DFS: O(V+E). Dijkstra: O((V+E) log V).\n"
        "Binary search: O(log n). Only on sorted data.\n"
        "Dynamic programming: identify overlapping subproblems + optimal substructure.\n\n"
        "Rules of thumb: n < 20 -> brute force fine. n < 10^4 -> O(n^2) OK. "
        "n < 10^6 -> need O(n log n). n < 10^8 -> need O(n).",
        "Introduction to Algorithms (CLRS)", "complexity,big_o,sorting,search,graph"));

    kb.saveDomainKnowledge(DK("algorithms", "Common Algorithm Patterns",
        "Two Pointers: sorted array problems, palindromes.\n"
        "Sliding Window: max/min subarray of size k, longest substring without repeats.\n"
        "Binary Search: not just sorted arrays - any monotonic predicate.\n"
        "BFS: shortest path in unweighted graph. Use for level-order traversal.\n"
        "DFS: topological sort, cycle detection, connected components.\n"
        "Dynamic Programming: break into subproblems, memoize. Bottom-up often faster.\n"
        "Greedy: local optimal -> global optimal. Prove greedy choice property.\n"
        "Divide and Conquer: split problem, solve subproblems, merge results.\n"
        "Union-Find: connected components, cycle detection in undirected graphs.\n"
        "Trie: prefix matching, autocomplete.\n"
        "Monotonic Stack: next greater/smaller element problems.",
        "Algorithm Design Manual (Skiena) + CLRS",
        "two_pointers,sliding_window,dp,bfs,dfs,greedy"));

    // -- Architecture --

    kb.saveDomainKnowledge(DK("architecture", "Software Architecture Principles",
        "Separation of Concerns: Each module handles one concern.\n"
        "Layered Architecture: Presentation -> Business Logic -> Data Access -> Database.\n"
        "Hexagonal Architecture (Ports and Adapters): Core business logic independent of "
        "frameworks, databases, UI. Adapters plug in from outside.\n"
        "Event-Driven Architecture: Components communicate via events, decoupled.\n"
        "CQRS: Command Query Responsibility Segregation - separate read and write models.\n"
        "Microservices: Independently deployable services.\n"
        "Monolith First: Start simple, split when you understand the domain.\n\n"
        "Architecture Decision Records (ADRs): Document WHY decisions were made.",
        "Clean Architecture (Martin) + Building Evolutionary Architectures",
        "architecture,hexagonal,layers,cqrs,microservices,adr"));

    // -- Testing --

    kb.saveDomainKnowledge(DK("testing", "Testing Strategy",
        "Test Pyramid: Many unit tests, fewer integration tests, few E2E tests.\n"
        "AAA Pattern: Arrange (setup) -> Act (execute) -> Assert (verify).\n"
        "Test names should describe behavior: 'should_return_empty_when_user_not_found'.\n"
        "Test edge cases: empty input, null, max values, boundary conditions, error paths.\n"
        "Property-based testing: generate random inputs, verify invariants hold.\n"
        "TDD cycle: Red (write failing test) -> Green (make it pass) -> Refactor.",
        "TDD (Kent Beck) + Growing OO Software by Tests (Freeman and Pryce)",
        "testing,tdd,unit_test,integration,mocking,aaa"));

    // -- Math --

    kb.saveDomainKnowledge(DK("math", "Linear Algebra Essentials",
        "Vector: dot product (a.b = |a||b|cos t), cross product (normal vector).\n"
        "Matrix multiplication: (AB)ij = sum Aik*Bkj. Not commutative: AB != BA.\n"
        "Transformation matrices (4x4 homogeneous): Translation, Rotation, Scale.\n"
        "Rotation: Quaternions avoid gimbal lock. q = w + xi + yj + zk.\n"
        "Eigenvalues/vectors: Av = lv. PCA = find principal axes of data.\n"
        "SVD: A = USV^T. Dimensionality reduction, least squares, pseudoinverse.\n"
        "Numerical stability: avoid subtracting nearly-equal numbers. Use Kahan summation.",
        "Linear Algebra (Strang) + 3D Math Primer for Graphics",
        "linear_algebra,matrix,quaternion,rotation,transform"));

    kb.saveDomainKnowledge(DK("math", "Probability and Statistics",
        "Bayes Theorem: P(A|B) = P(B|A)*P(A) / P(B). Update beliefs with evidence.\n"
        "Normal distribution: 68-95-99.7 rule (within 1/2/3 standard deviations).\n"
        "Central Limit Theorem: sum of many independent random variables -> normal.\n"
        "Correlation != causation. Simpson paradox: aggregate trend reverses in subgroups.\n"
        "Monte Carlo methods: estimate by random sampling. Good for high-dimensional integrals.",
        "Probability and Statistics for Engineers (Walpole)",
        "probability,bayes,statistics,normal_distribution,monte_carlo"));

    // -- Physics --

    kb.saveDomainKnowledge(DK("physics", "Classical Mechanics for Simulations",
        "Newton Laws: F=ma, action/reaction pairs, inertia.\n"
        "Kinematics: x(t) = x0 + v0*t + 0.5*a*t^2. v = v0 + a*t.\n"
        "Integration methods for game physics:\n"
        "  Euler (simple, inaccurate): x += v*dt; v += a*dt;\n"
        "  Verlet (stable, no velocity): x_new = 2*x - x_old + a*dt^2;\n"
        "  RK4 (accurate, expensive): k1=f(t,y), k2=f(t+h/2,y+h*k1/2), etc.\n"
        "Collision detection: AABB (fast, rough), SAT (precise convex), GJK (general convex).\n"
        "Rigid body: angular velocity w, torque t = I*alpha, moment of inertia I.\n"
        "Energy: KE = 0.5*m*v^2, PE = m*g*h. Conservation of energy/momentum.",
        "Game Physics Engine Development (Millington) + Feynman Lectures Vol 1",
        "physics,mechanics,collision,verlet,integration,rigid_body"));

    // -- Project Management --

    kb.saveDomainKnowledge(DK("project_management", "Estimation and Planning",
        "Hofstadter Law: It always takes longer than you expect, even accounting for this law.\n"
        "Estimation techniques:\n"
        "  T-shirt sizing (XS/S/M/L/XL) for rough planning.\n"
        "  Three-point: (optimistic + 4*likely + pessimistic) / 6.\n"
        "Break tasks to <= 1 day. If you can't estimate, spike first (timeboxed research).\n"
        "Technical debt: Track it. Pay it down regularly (~20% of sprint capacity).\n"
        "Premature optimization is the root of all evil (Knuth). But: architecture decisions "
        "made early are expensive to change later.",
        "The Mythical Man-Month (Brooks) + Agile Estimating and Planning (Cohn)",
        "estimation,planning,agile,technical_debt,sprint"));

    // -- Security --

    kb.saveDomainKnowledge(DK("security", "OWASP Top 10 and Secure Coding",
        "1. Injection (SQL, OS): Use parameterized queries. Never build SQL from strings.\n"
        "2. Broken Authentication: Use bcrypt/scrypt/argon2 for passwords. Enforce MFA.\n"
        "3. Sensitive Data Exposure: Encrypt at rest and in transit. Don't log secrets.\n"
        "4. XSS: Escape output. Use Content-Security-Policy header.\n"
        "5. Broken Access Control: Check permissions on every request. Default deny.\n"
        "6. Security Misconfiguration: Disable default accounts, directory listing.\n"
        "7. CSRF: Use anti-CSRF tokens. SameSite cookie attribute.\n"
        "8. Insecure Deserialization: Never deserialize untrusted data without validation.\n"
        "9. Components with Known Vulnerabilities: Keep dependencies updated.\n"
        "10. Insufficient Logging: Log auth events, access control failures.\n\n"
        "Principle of Least Privilege. Defense in Depth. Never trust client input.",
        "OWASP Top 10 + The Web Application Hacker Handbook",
        "security,owasp,injection,xss,csrf,authentication"));

    spdlog::info("Knowledge base seeded with foundational software engineering knowledge");
}

} // namespace wizard::index
