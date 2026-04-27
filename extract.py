import sys

with open('src/team_app/automation_controller.cpp', 'r', encoding='utf-8') as f:
    lines = f.readlines()

def get_method_lines(name):
    start = -1
    end = -1
    brace_count = 0
    in_method = False
    has_brace = False
    for i, line in enumerate(lines):
        if not in_method and line.startswith('json AutomationController::' + name):
            start = i
            in_method = True
        
        if in_method:
            if '{' in line:
                has_brace = True
            brace_count += line.count('{') - line.count('}')
            if has_brace and brace_count == 0:
                end = i
                break
    return lines[start:end+1] if start != -1 and end != -1 else []

m1 = get_method_lines('buildV1Snapshot')
m2 = get_method_lines('buildLightweightV1Snapshot')
m3 = get_method_lines('buildBeaconEntry')

with open('src/team_app/automation_controller_snapshots.cpp', 'w', encoding='utf-8') as f:
    f.write('// Mechanical slice from automation_controller.cpp — snapshot builders.\n\n')
    f.write('#include "automation_controller.h"\n')
    f.write('#include "automation_controller_internal.h"\n')
    f.write('#include "platform_utils.h"\n')
    f.write('#include "team_workflow_state.h"\n\n')
    f.write('#include <nlohmann/json.hpp>\n\n')
    f.write('using json = nlohmann::json;\n')
    f.write('using namespace team_app::automation_controller_internal;\n\n')
    f.write('namespace team_app {\n\n')
    f.writelines(m1)
    f.write('\n')
    f.writelines(m2)
    f.write('\n')
    f.writelines(m3)
    f.write('\n} // namespace team_app\n')

# remove them from automation_controller.cpp
output = []
i = 0
while i < len(lines):
    line = lines[i]
    
    # Remove inline functions
    if line.startswith('std::string utf8PathString(') or \
       line.startswith('unsigned long long envUnsignedLongLongOrDefault(') or \
       line.startswith('std::string headExcerpt(') or \
       line.startswith('std::filesystem::path beaconPath() {'):
        brace_count = 0
        has_brace = False
        while i < len(lines):
            l = lines[i]
            brace_count += l.count('{') - l.count('}')
            if '{' in l:
                has_brace = True
            i += 1
            if has_brace and brace_count == 0:
                break
        continue

    is_start = False
    for name in ['buildV1Snapshot', 'buildLightweightV1Snapshot', 'buildBeaconEntry']:
        if line.startswith('json AutomationController::' + name):
            is_start = True
            break
    if is_start:
        brace_count = 0
        has_brace = False
        while i < len(lines):
            l = lines[i]
            brace_count += l.count('{') - l.count('}')
            if '{' in l:
                has_brace = True
            i += 1
            if has_brace and brace_count == 0:
                break
    else:
        output.append(line)
        i += 1

with open('src/team_app/automation_controller.cpp', 'w', encoding='utf-8') as f:
    f.writelines(output)
