// NAS AI Space closure-based Embind modifications, MIT license.
function craftInvokerFunction(humanName,argTypes,classType,cppInvokerFunc,cppTargetFunc,isAsync){
  if(argTypes.length<2)throwBindingError('Invalid argument type list');
  const method=argTypes[1]!==null&&classType!==null,stack=argTypes.slice(1).some(type=>type!==null&&type.destructorFunction===undefined);
  return createNamedFunction(humanName,function(...args){
    if(args.length!==argTypes.length-2)throwBindingError('Invalid argument count for '+humanName);
    const destructors=[],wired=[cppTargetFunc],cleanup=[];
    const convert=(type,value)=>{const result=type.toWireType(stack?destructors:null,value);if(!stack&&type.destructorFunction)cleanup.push([type.destructorFunction,result]);return result;};
    const done=()=>{if(stack)runDestructors(destructors);else for(const [destroy,value] of cleanup)destroy(value);};
    try{
      if(method)wired.push(convert(argTypes[1],this));
      for(let i=0;i<args.length;i++)wired.push(convert(argTypes[i+2],args[i]));
      const raw=cppInvokerFunc(...wired);
      return argTypes[0].name==='void'?undefined:argTypes[0].fromWireType(raw);
    }finally{done();}
  });
}
function __emval_get_method_caller(argCount,argTypes){const types=emval_lookupTypes(argCount,argTypes),ret=types.shift();const signature=ret.name+'_$'+types.map(t=>t.name).join('_')+'$';if(emval_registeredMethods[signature]!==undefined)return emval_registeredMethods[signature];const id=emval_addMethodCaller(function(handle,name,destructors,pointer){const args=[];for(const type of types){args.push(type.readValueFromPointer(pointer));pointer+=type.argPackAdvance;}try{const value=handle[name](...args);return ret.isVoid?undefined:ret.toWireType(destructors,value);}finally{types.forEach((type,i)=>{if(type.deleteObject)type.deleteObject(args[i]);});}});emval_registeredMethods[signature]=id;return id;}

function createNamedFunction(name,body){const fn=function(){return body.apply(this,arguments)};Object.defineProperty(fn,"name",{value:makeLegalFunctionName(name)});return fn}

function craftEmvalAllocator(argCount){return function(constructor,argTypes,args){const values=[];for(let i=0;i<argCount;i++){const type=requireRegisteredType(HEAPU32[argTypes>>2],"parameter "+i);values.push(type.readValueFromPointer(args));args+=type.argPackAdvance;argTypes+=4}return Emval.toHandle(Reflect.construct(constructor,values))}}
