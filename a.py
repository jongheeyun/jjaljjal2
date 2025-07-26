def solve():
    num = 1001
    k = []
    for i in range(1, num):
        if str(i).count('4') == 0:
            k.append(i)
            print(i)
    k.sort()
    print(k)
    print(k[639])
    print()

solve()
            
        

