from django.shortcuts import render

def index(request):
    return render(request, 'index/index.html')

def signup(request):
    return render(request, 'index/signup.html')

def login(request):
    return render(request, 'index/login.html')